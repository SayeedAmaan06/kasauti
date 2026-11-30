"""Small pieces of the command line: error lines, CI helpers, calibrate, power."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import typer
from pydantic import BaseModel
from typer.testing import CliRunner

from kasauti import ci as ci_module
from kasauti.ci import CiOptions, _comment, _relative_config, _run_base
from kasauti.cli import app
from kasauti.commands_base import guarded
from kasauti.commands_tools import trial_discordance
from kasauti.files import CliError
from kasauti.models import CaseOutput, CaseScore, CheckResult, RunManifest, RunResult

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def _invoke(*args: str) -> Any:
    return CliRunner().invoke(app, list(args), catch_exceptions=False)


def _call(func: Any) -> int:
    with pytest.raises(typer.Exit) as info:
        func()
    return int(info.value.exit_code)


def test_unexpected_errors_show_the_type_only(capsys: pytest.CaptureFixture[str]) -> None:
    @guarded
    def boom() -> None:
        raise RuntimeError("customer secret text")

    assert _call(boom) == 2
    err = capsys.readouterr().err
    assert "RuntimeError" in err
    assert "customer secret" not in err


def test_validation_errors_show_locations_only(capsys: pytest.CaptureFixture[str]) -> None:
    class Thing(BaseModel):
        n: int

    @guarded
    def bad() -> None:
        Thing.model_validate({"n": "private-value"})

    assert _call(bad) == 2
    err = capsys.readouterr().err
    assert "n" in err
    assert "private-value" not in err


@pytest.mark.parametrize(
    ("exc", "text"),
    [
        (KeyError("case-data-key"), "KeyError while reading input"),
        (UnicodeDecodeError("utf-8", b"secret", 0, 1, "bad"), "UnicodeDecodeError while reading"),
        (UnicodeEncodeError("cp1252", "secret", 0, 1, "bad"), "UnicodeEncodeError while writing"),
        (FileNotFoundError(2, "No such file", "x.txt"), "x.txt"),
        (CliError("custom", 1), "custom"),
    ],
)
def test_known_errors_are_one_line(
    exc: Exception, text: str, capsys: pytest.CaptureFixture[str]
) -> None:
    @guarded
    def raiser() -> None:
        raise exc

    code = _call(raiser)

    err = capsys.readouterr().err
    assert text in err
    assert err.startswith("kasauti: error:")
    assert code == (1 if isinstance(exc, CliError) else 2)


def test_comment_without_settings_is_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)

    warnings = _comment("body", "toy", None, CiOptions(comment=True))

    assert warnings == ["comment not posted: GITHUB_REPOSITORY, GITHUB_TOKEN, --pr not set"]


def test_comment_http_failure_is_a_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_a: object, **_k: object) -> None:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("kasauti.commands_comment.upsert_comment", broken)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")

    warnings = _comment("body", "toy", "tok", CiOptions(comment=True, pr=3))

    assert warnings == ["comment not posted: ConnectError"]


def test_relative_config_must_be_inside_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    assert _relative_config(Path("a/kasauti.yaml")) == Path("a/kasauti.yaml")
    assert _relative_config(tmp_path / "k.yaml") == Path("k.yaml")
    with pytest.raises(CliError):
        _relative_config(tmp_path.parent / "k.yaml")


def test_base_run_failure_relays_only_kasauti_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(*_a: object) -> tuple[int, str]:
        return 2, "target printed PRIVATE DATA\nkasauti: error: no suite named 'toy'\n"

    monkeypatch.setattr(ci_module, "_run_child", fake_run)

    with pytest.raises(CliError) as info:
        _run_base(
            tmp_path / "k.yaml",
            "toy",
            tmp_path,
            out=tmp_path / "base.json",
            cache_dir=tmp_path,
            opts=CiOptions(),
        )

    assert "no suite named 'toy'" in str(info.value)
    assert "PRIVATE" not in str(info.value)


def test_base_run_that_cannot_start_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_run(*_a: object) -> tuple[int, str]:
        raise OSError("nope")

    monkeypatch.setattr(ci_module, "_run_child", fake_run)

    with pytest.raises(CliError, match="could not start"):
        _run_base(
            tmp_path / "k.yaml",
            "toy",
            tmp_path,
            out=tmp_path / "b.json",
            cache_dir=tmp_path,
            opts=CiOptions(replay=True, trials=2),
        )


def test_base_dir_must_exist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    result = _invoke("ci", "--suite", "toy", "--base-dir", str(tmp_path / "missing"))

    assert result.exit_code == 2
    assert "not a directory" in result.stderr


def _manifest(trials: int) -> RunManifest:
    return RunManifest(
        suite="toy",
        split="dev",
        git_sha="a",
        cases_hash="c",
        target_fingerprint="f",
        kasauti_version="0.1.0",
        seed=0,
        started_at=datetime(2026, 12, 1, tzinfo=UTC),
        trials=trials,
    )


def _score(case: str, trial: int, passed: bool) -> CaseScore:
    result = CheckResult(check="equals", metric="m", score=float(passed), passed=passed)
    return CaseScore(case_id=case, trial=trial, tier="quality", results=[result])


def test_trial_discordance_measures_disagreement() -> None:
    scores = [
        _score("a", 0, True),
        _score("a", 1, False),
        _score("b", 0, True),
        _score("b", 1, True),
    ]
    outputs = [CaseOutput(case_id=s.case_id, trial=s.trial) for s in scores]
    run = RunResult(manifest=_manifest(2), outputs=outputs, scores=scores)

    assert trial_discordance(run, "m") == pytest.approx(0.5)
    assert trial_discordance(run, "absent") is None
    single = run.model_copy(update={"manifest": _manifest(1)})
    assert trial_discordance(single, "m") is None


class FakeJudge:
    """Says no to every criterion, which needs no evidence quote."""

    def __init__(self) -> None:
        self.closed = False

    async def complete(self, model: str, system: str, user: str, *, json_schema: Any = None) -> str:
        return json.dumps({"criteria": [{"id": "polite", "verdict": False, "evidence": ""}]})

    async def aclose(self) -> None:
        self.closed = True


def test_judge_calibrate_needs_the_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KASAUTI_NO_KEY", raising=False)

    result = _invoke(
        "judge",
        "calibrate",
        "--rubric",
        "r.yaml",
        "--labels",
        "l.csv",
        "--model",
        "m",
        "--out",
        str(tmp_path / "c.json"),
        "--api-key-env",
        "KASAUTI_NO_KEY",
    )

    assert result.exit_code == 2
    assert "KASAUTI_NO_KEY" in result.stderr


def test_judge_calibrate_writes_and_describes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeJudge()
    monkeypatch.setattr("kasauti.commands_suite.make_client", lambda *_a: fake)
    monkeypatch.setenv("KASAUTI_TEST_KEY", "k")
    rubric = tmp_path / "r.yaml"
    rubric.write_text(
        "name: r\nversion: 1\ncriteria:\n  - id: polite\n    question: Polite?\n", encoding="utf-8"
    )
    labels = tmp_path / "l.csv"
    labels.write_text("id,output,human\na,hello there,yes\nb,go away,no\n", encoding="utf-8")

    result = _invoke(
        "judge",
        "calibrate",
        "--rubric",
        str(rubric),
        "--labels",
        str(labels),
        "--model",
        "m",
        "--out",
        str(tmp_path / "c.json"),
        "--api-key-env",
        "KASAUTI_TEST_KEY",
    )

    assert fake.closed
    assert result.exit_code == 0, result.stderr
    assert "judge J = 0.00" in result.stdout
    assert (tmp_path / "c.json").is_file()


def test_report_refuses_an_unknown_format(tmp_path: Path) -> None:
    result = _invoke("report", "--comparison", str(tmp_path / "x.json"), "--format", "html")

    assert result.exit_code == 2


def test_run_refuses_an_unknown_split(tmp_path: Path) -> None:
    result = _invoke(
        "run",
        "--config",
        str(FIXTURES / "kasauti.yaml"),
        "--suite",
        "toy",
        "--out",
        str(tmp_path / "r.json"),
        "--split",
        "test",
    )

    assert result.exit_code == 2
    assert "--split" in result.stderr


def test_gate_refuses_another_suite(tmp_path: Path) -> None:
    from kasauti.files import ComparisonFile, write_model
    from kasauti.models import Comparison, GateSpec

    file = ComparisonFile(
        suite="toy",
        comparison=Comparison(deltas=[]),
        gate=GateSpec(),
        manifests={"base": _manifest(1), "head": _manifest(1)},
    )
    write_model(tmp_path / "cmp.json", file)

    result = _invoke("gate", "--comparison", str(tmp_path / "cmp.json"), "--suite", "other")

    assert result.exit_code == 2
    assert "other" in result.stderr


def test_no_arguments_shows_help() -> None:
    result = CliRunner().invoke(app, [])

    assert "Usage" in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("flag", "value", "text"),
    [
        ("--api-key-env", "GITHUB_TOKEN", "--api-key-env"),
        ("--api-key-env", "ACTIONS_RUNTIME_TOKEN", "--api-key-env"),
        ("--base-url", "http://judge.example.com/v1", "--base-url"),
    ],
)
def test_judge_calibrate_refuses_runner_secrets_and_bad_urls(
    tmp_path: Path, flag: str, value: str, text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GITHUB_TOKEN", "ghs_should_never_be_used")
    args = ["judge", "calibrate", "--rubric", "r.yaml", "--labels", "l.csv", "--model", "m"]
    result = _invoke(*args, "--out", str(tmp_path / "c.json"), flag, value)

    assert result.exit_code == 2
    assert text in result.stderr
    assert "ghs_should_never_be_used" not in result.stderr


def test_a_warning_is_always_one_line(capsys: pytest.CaptureFixture[str]) -> None:
    from kasauti.commands_base import warning_line

    warning_line("first\n::add-mask::x\r\nthird")

    err = capsys.readouterr().err
    assert err.count("\n") == 1
    assert err.startswith("kasauti: warning: first ::add-mask::x third")
