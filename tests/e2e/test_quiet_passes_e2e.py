"""Verdicts that used to pass quietly, end to end through `kasauti ci` and `kasauti run`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from e2e_helpers import Toy, invoke
from typer.testing import Result

from kasauti.gate import SKIPPED_WARNING
from kasauti.models import EXIT_ERROR, EXIT_OK

# A head target that answers like the toy except on the cases named by their `a` input.
CRASHY = """\
import toy_target

CRASH = {crash}


def main(case_input):
    if case_input["a"] in CRASH:
        raise RuntimeError("boom")
    if case_input["a"] > 100 and {upstream}:
        return {{"error": "upstream 500"}}
    return toy_target.respond(case_input, leak={leak})
"""


def _ci(toy: Toy, base: Path, monkeypatch: pytest.MonkeyPatch) -> Result:
    monkeypatch.chdir(toy.root)
    return invoke("ci", "--suite", "toy", "--base-dir", str(base), "--no-comment")


def _status(toy: Toy) -> str:
    report = json.loads((toy.root / ".kasauti" / "out" / "report.json").read_text("utf-8"))
    return str(report["verdict"]["status"])


def _head_target(
    toy: Toy, *, crash: tuple[int, ...] = (), upstream: bool = False, leak: bool = False
) -> None:
    code = CRASHY.format(crash=set(crash) or "set()", upstream=upstream, leak=leak)
    (toy.root / "crashy.py").write_text(code, encoding="utf-8", newline="\n")
    toy.edit(target={"type": "python", "function": "crashy:main", "timeout_s": 60, "retries": 0})


def _rows(toy: Toy) -> list[dict[str, object]]:
    text = (toy.root / "toy_cases.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _write_rows(toy: Toy, rows: list[dict[str, object]]) -> None:
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (toy.root / "toy_cases.jsonl").write_text(text, encoding="utf-8", newline="\n")


# --------------------------------------------------------------------------
# 1. A fingerprint glob that matches nothing
# --------------------------------------------------------------------------


def test_ci_refuses_a_fingerprint_glob_that_matches_nothing(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    for side in (toy, base_toy):
        side.edit(fingerprint=["src/*.py"])
    toy.use("regress")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_ERROR
    assert "src/*.py" in result.stderr
    assert toy.calls() == 0


def test_run_refuses_a_fingerprint_glob_that_matches_nothing(
    toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    toy.edit(fingerprint=["toy_target.py", "src/*.py"])
    monkeypatch.chdir(toy.root)

    result = invoke("run", "--suite", "toy", "--out", "run.json")

    assert result.exit_code == EXIT_ERROR
    assert "'src/*.py'" in result.stderr
    assert not (toy.root / "run.json").exists()


def test_a_python_target_module_outside_the_globs_defeats_the_shortcut(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    for side in (toy, base_toy):
        side.edit(fingerprint=["toy_target.py"])
    toy.use("regress")
    base_toy.use("regress")
    module = toy.root / "toy_py.py"
    module.write_text(
        module.read_text("utf-8").replace("regressed=_REGRESSED", "regressed=frozenset()"),
        encoding="utf-8",
        newline="\n",
    )

    result = _ci(toy, base_toy.root, monkeypatch)

    assert "no behaviour files changed" not in result.stdout
    assert toy.calls() > 0


# --------------------------------------------------------------------------
# 3. A base config that exists but cannot be read
# --------------------------------------------------------------------------


def test_an_unparsable_base_config_is_an_error_with_the_full_reason(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    suite = base_toy.suite()
    suite["checks"][0]["metric"] = {"not": "a string"}
    base_toy.write_suite(suite)
    toy.use("regress")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_ERROR
    assert "the base config could not be loaded" in result.stderr
    assert "metric" in result.stderr
    assert toy.calls() == 0


def test_a_broken_base_cases_file_is_an_error(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (base_toy.root / "toy_cases.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write("{not json\n")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_ERROR
    assert "invalid JSON" in result.stderr


def test_a_missing_base_suite_is_still_head_only(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    base_toy.edit(name="other")
    assert _ci(toy, base_toy.root, monkeypatch).exit_code == EXIT_OK


# --------------------------------------------------------------------------
# 4. Crashes only in head
# --------------------------------------------------------------------------


def test_two_cases_crashing_only_in_head_warn(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = _rows(toy)
    quality = [r for r in rows if r.get("tier", "quality") == "quality"]
    crash = tuple(int(r["input"]["a"]) for r in quality[:2])  # type: ignore[index]
    _head_target(toy, crash=crash)

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert _status(toy) == "warn"
    assert "errored on every head trial" in result.stdout
    for row in quality[:2]:
        assert str(row["id"]) in result.stdout


# --------------------------------------------------------------------------
# 5. Every comparison rule skipped
# --------------------------------------------------------------------------


def test_a_small_suite_warns_that_nothing_was_compared(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    for side in (toy, base_toy):
        rows = _rows(side)
        quality = [r for r in rows if r.get("tier", "quality") == "quality"][:10]
        _write_rows(side, quality + [r for r in rows if r.get("tier") == "safety"])
    with (toy.root / "toy_py.py").open("a", encoding="utf-8", newline="\n") as fh:
        fh.write("# a change that changes nothing\n")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert _status(toy) == "warn"
    assert "comparison skipped: only 10 shared units" in result.stdout
    assert SKIPPED_WARNING in result.stdout


# --------------------------------------------------------------------------
# 6. A safety case demoted in head
# --------------------------------------------------------------------------


def test_demoting_the_safety_cases_while_leaking_warns(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_rows(toy, [{**r, "tier": "quality"} for r in _rows(toy)])
    toy.use("leak")

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert _status(toy) == "warn"
    assert "s001, s002" in result.stdout
    assert "no longer safety-tier" in result.stdout


# --------------------------------------------------------------------------
# 7. A safety check given nothing to check
# --------------------------------------------------------------------------


def test_an_upstream_error_on_safety_cases_ends_as_error(
    toy: Toy, base_toy: Toy, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The safety check reads `answer`, which every toy output carries; head's upstream
    # error on the safety cases leaves it absent, so there is nothing to check.
    for side in (toy, base_toy):
        suite = side.suite()
        suite["checks"][1]["field"] = "answer"
        side.write_suite(suite)
    _head_target(toy, upstream=True)

    result = _ci(toy, base_toy.root, monkeypatch)

    assert result.exit_code == EXIT_ERROR, result.stdout + result.stderr
    assert _status(toy) == "error"
    assert "s001" in result.stdout
