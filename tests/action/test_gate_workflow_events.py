"""The reusable workflow never skips every job and stays green, and handles a suite with no
holdout cases as information."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from action_helpers import GATE, load, needs_bash, read_outputs, run_script, step_by_id

from kasauti.cli import NO_HOLDOUT_CASES

EVENTS = [
    ("pull_request", "refs/pull/1/merge"),
    ("push", "refs/heads/main"),
    ("push", "refs/heads/feature"),
    ("merge_group", "refs/heads/gh-readonly-queue/main/pr-1"),
    ("workflow_dispatch", "refs/heads/main"),
    ("schedule", "refs/heads/main"),
    ("release", "refs/tags/v1"),
]
SUPPORTED = {("pull_request", "refs/pull/1/merge"), ("push", "refs/heads/main")}


@pytest.fixture(scope="module")
def gate() -> dict[str, Any]:
    return load(GATE)


def _runs(condition: str, event: str, ref: str) -> bool:
    """Evaluate the small subset of the expression language these conditions use."""
    text = condition.removeprefix("${{").removesuffix("}}").strip()
    text = text.replace("github.event_name", repr(event)).replace("github.ref", repr(ref))
    text = text.replace("!=", " NE ").replace("&&", " and ").replace("||", " or ")
    text = re.sub(r"!\s*\(", " not (", text).replace(" NE ", " != ")
    assert re.fullmatch(r"[\w\s'()=!./-]*", text), text
    return bool(eval(text))


@pytest.mark.parametrize(("event", "ref"), EVENTS)
def test_exactly_one_job_runs_for_every_event(gate: dict[str, Any], event: str, ref: str) -> None:
    running = [name for name, job in gate["jobs"].items() if _runs(job["if"], event, ref)]
    assert len(running) == 1, running
    if (event, ref) in SUPPORTED:
        assert running[0] in {"gate", "holdout"}
    else:
        assert running[0] == "unsupported-event"


def test_the_unsupported_event_job_fails_and_names_the_event(gate: dict[str, Any]) -> None:
    job = gate["jobs"]["unsupported-event"]
    assert job["permissions"] == {"contents": "read"}
    (step,) = job["steps"]
    assert step["env"]["KASAUTI_EVENT"] == "${{ github.event_name }}"
    assert "$KASAUTI_EVENT" in step["run"]
    assert "exit 1" in step["run"]


@needs_bash
def test_the_unsupported_event_step_exits_non_zero(gate: dict[str, Any], tmp_path: Path) -> None:
    (step,) = gate["jobs"]["unsupported-event"]["steps"]
    done = run_script(
        step["run"], cwd=tmp_path, env={"KASAUTI_EVENT": "merge_group", "KASAUTI_REF": "x"}
    )
    assert done.returncode != 0
    assert "merge_group" in done.stdout


def _fake_kasauti(tmp_path: Path, message: str, code: int) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "kasauti"
    fake.write_text(
        f"#!/usr/bin/env bash\necho 'kasauti: error: {message}' >&2\nexit {code}\n",
        encoding="utf-8",
        newline="\n",
    )
    fake.chmod(0o755)
    return bin_dir


def _holdout_env(tmp_path: Path) -> dict[str, str]:
    return {
        "KASAUTI_CONFIG": "kasauti.yaml",
        "KASAUTI_SUITE": "s",
        "KASAUTI_TRIALS": "",
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_OUTPUT": str(tmp_path / "out"),
    }


@needs_bash
def test_no_holdout_cases_is_information_not_a_failure(
    gate: dict[str, Any], tmp_path: Path
) -> None:
    step = step_by_id({"jobs": {"holdout": gate["jobs"]["holdout"]}}, "holdout")
    bin_dir = _fake_kasauti(tmp_path, NO_HOLDOUT_CASES, 2)
    done = run_script(step["run"], cwd=tmp_path, env=_holdout_env(tmp_path), extra_path=bin_dir)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "::notice" in done.stdout
    assert read_outputs(tmp_path / "out")["ran"] == "false"


@needs_bash
def test_any_other_holdout_error_still_fails(gate: dict[str, Any], tmp_path: Path) -> None:
    step = step_by_id({"jobs": {"holdout": gate["jobs"]["holdout"]}}, "holdout")
    bin_dir = _fake_kasauti(tmp_path, "error rate 50.0% is above max_error_rate", 2)
    done = run_script(step["run"], cwd=tmp_path, env=_holdout_env(tmp_path), extra_path=bin_dir)
    assert done.returncode == 2


def test_the_gap_report_is_skipped_when_no_holdout_case_ran(gate: dict[str, Any]) -> None:
    step = step_by_id({"jobs": {"holdout": gate["jobs"]["holdout"]}}, "gap")
    assert step["if"] == "steps.holdout.outputs.ran == 'true'"
