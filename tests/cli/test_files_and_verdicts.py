"""cmp.json, run files and the verdict derived from them."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from kasauti.cli import app
from kasauti.commands_report import case_details, verdict_of
from kasauti.files import (
    CliError,
    ComparisonFile,
    read_comparison,
    read_run,
    write_model,
    write_text,
)
from kasauti.models import (
    Case,
    CaseOutput,
    CaseScore,
    CheckResult,
    Comparison,
    GateSpec,
    RunManifest,
    RunResult,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
FIXTURE_RUN = FIXTURES / "runs" / "base.json"
FIXTURE_CONFIG = FIXTURES / "kasauti.yaml"


def _invoke(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), catch_exceptions=False)


def _manifest() -> RunManifest:
    return RunManifest(
        suite="toy",
        split="dev",
        git_sha="abc",
        cases_hash="c",
        target_fingerprint="f",
        kasauti_version="0.1.0",
        seed=0,
        started_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


def _file(**update: object) -> ComparisonFile:
    data: dict[str, object] = {
        "suite": "toy",
        "comparison": Comparison(deltas=[]),
        "gate": GateSpec(),
        "manifests": {"base": _manifest(), "head": _manifest()},
    }
    data.update(update)
    return ComparisonFile.model_validate(data)


def test_comparison_file_round_trips(tmp_path: Path) -> None:
    file = _file(extra_reasons=["why"])
    write_model(tmp_path / "cmp.json", file)

    assert read_comparison(tmp_path / "cmp.json") == file


def test_unknown_schema_version_is_refused_with_the_model_message(tmp_path: Path) -> None:
    data = json.loads(_file().model_dump_json())
    data["schema_version"] = 99
    (tmp_path / "cmp.json").write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(CliError, match="schema_version 99; this kasauti reads version 1"):
        read_comparison(tmp_path / "cmp.json")


def test_run_file_with_unknown_version_is_refused(tmp_path: Path) -> None:
    data = json.loads(FIXTURE_RUN.read_text(encoding="utf-8"))
    data["manifest"]["schema_version"] = 7
    (tmp_path / "run.json").write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(CliError, match="schema_version 7"):
        read_run(tmp_path / "run.json")


def test_comparison_file_needs_both_manifests() -> None:
    with pytest.raises(ValueError, match="base and head"):
        _file(manifests={"head": _manifest()})


@pytest.mark.parametrize(
    ("content", "match"),
    [(None, "not found"), (b"\xff\xfe", "not UTF-8"), (b'{"secret": "x"}', "invalid run file")],
)
def test_read_errors_name_the_file_not_the_content(
    tmp_path: Path, content: bytes | None, match: str
) -> None:
    path = tmp_path / "run.json"
    if content is not None:
        path.write_bytes(content)

    with pytest.raises(CliError, match=match) as info:
        read_run(path)

    assert 'secret": "x' not in str(info.value)


def test_write_text_uses_lf(tmp_path: Path) -> None:
    write_text(tmp_path / "a" / "b.md", "one\ntwo\n")

    assert (tmp_path / "a" / "b.md").read_bytes() == b"one\ntwo\n"


def test_write_text_failure_is_a_cli_error(tmp_path: Path) -> None:
    (tmp_path / "file").write_text("x", encoding="utf-8")

    with pytest.raises(CliError, match="cannot write"):
        write_text(tmp_path / "file" / "child.md", "x")


def _run(outputs: list[CaseOutput], scores: list[CaseScore]) -> RunResult:
    return RunResult(manifest=_manifest(), outputs=outputs, scores=scores)


def test_a_safety_case_with_no_results_ends_as_error_through_compare_and_gate(
    tmp_path: Path,
) -> None:
    data = json.loads(FIXTURE_RUN.read_text(encoding="utf-8"))
    for score in data["scores"]:
        if score["case_id"] == "s001":
            score["results"] = []
    (tmp_path / "head.json").write_text(json.dumps(data), encoding="utf-8")
    cmp = tmp_path / "cmp.json"

    compared = _invoke(
        "compare",
        "--config",
        str(FIXTURE_CONFIG),
        "--base",
        str(FIXTURE_RUN),
        "--head",
        str(tmp_path / "head.json"),
        "--out",
        str(cmp),
    )
    gated = _invoke("gate", "--comparison", str(cmp))

    assert compared.exit_code == 0, compared.stderr
    assert gated.exit_code == 2
    assert "s001" in gated.stdout
    assert read_comparison(cmp).comparison.safety_unchecked == ["s001"]


def test_an_unchecked_safety_case_is_an_error_verdict() -> None:
    verdict = verdict_of(_file(comparison=Comparison(deltas=[], safety_unchecked=["s1"])))

    assert verdict.status == "error"
    assert verdict.exit_code == 2
    assert "s1" in verdict.reasons[0]


def test_shortcut_file_is_a_pass() -> None:
    verdict = verdict_of(_file(shortcut="no behaviour files changed"))

    assert verdict.status == "pass"
    assert verdict.reasons == ["no behaviour files changed"]


def test_extra_reasons_join_the_verdict() -> None:
    verdict = verdict_of(_file(extra_reasons=["head only"]))

    assert verdict.reasons[-1] == "head only"


def test_case_details_hold_input_output_and_failed_checks() -> None:
    fail = CheckResult(check="equals", metric="answer", score=0, passed=False, detail="differs")
    ok = CheckResult(check="equals", metric="answer", score=1, passed=True)
    run = _run(
        [
            CaseOutput(case_id="a", trial=0, output={"answer": "x" * 400}),
            CaseOutput(case_id="b", trial=0, output={"answer": 1}),
            CaseOutput(case_id="c", trial=0, error="timeout"),
        ],
        [
            CaseScore(case_id="a", trial=0, tier="quality", results=[fail]),
            CaseScore(case_id="b", trial=0, tier="quality", results=[ok]),
            CaseScore(case_id="c", trial=0, tier="quality", results=[]),
        ],
    )
    cases = [Case(id="a", input={"q": 1})]

    details = case_details(run, cases)

    assert set(details) == {"a", "c"}
    assert details["a"][0] == 'input: {"q":1}'
    assert details["a"][1].endswith("...")
    assert details["a"][2] == "equals: differs"
    assert details["c"] == ["error: timeout"]
