"""UTF-8 terminal output, the run error rate and ``power`` on the shared code paths."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import yaml
from typer.testing import CliRunner

from kasauti.cli import app, run_error_problem
from kasauti.files import ComparisonFile, write_model
from kasauti.models import (
    EXIT_FAIL,
    CaseOutput,
    CaseScore,
    CheckResult,
    Comparison,
    GateSpec,
    RunManifest,
    RunResult,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
DEVANAGARI_ID = "सुरक्षा-001"


def _manifest() -> RunManifest:
    return RunManifest(
        suite="toy",
        split="dev",
        git_sha="a",
        cases_hash="c",
        target_fingerprint="f",
        kasauti_version="0.1.0",
        seed=0,
        started_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_a_non_ascii_case_id_never_crashes_a_cp1252_pipe(tmp_path: Path) -> None:
    failure = f"{DEVANAGARI_ID}: must_not_claim (trial 0)"
    file = ComparisonFile(
        suite="toy",
        comparison=Comparison(deltas=[], safety_failures=[failure]),
        gate=GateSpec(),
        manifests={"base": _manifest(), "head": _manifest()},
    )
    write_model(tmp_path / "cmp.json", file)
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    env.pop("PYTHONUTF8", None)

    done = subprocess.run(
        [sys.executable, "-m", "kasauti", "gate", "--comparison", str(tmp_path / "cmp.json")],
        capture_output=True,
        env=env,
        check=False,
    )

    assert done.returncode == EXIT_FAIL, done.stderr.decode("utf-8", "replace")
    assert DEVANAGARI_ID in done.stdout.decode("utf-8")
    assert b"Traceback" not in done.stderr


def _scored(errors: int, total: int) -> RunResult:
    outputs = [CaseOutput(case_id=f"c{i}", trial=0, output={}) for i in range(total)]
    scores = [
        CaseScore(
            case_id=f"c{i}",
            trial=0,
            tier="quality",
            results=[
                CheckResult(
                    check="judge",
                    metric="m",
                    score=0,
                    passed=False,
                    error="judge outage" if i < errors else None,
                )
            ],
        )
        for i in range(total)
    ]
    return RunResult(manifest=_manifest(), outputs=outputs, scores=scores)


def test_the_run_error_rate_counts_broken_checks() -> None:
    assert run_error_problem(_scored(3, 10), 0.2) is not None
    assert run_error_problem(_scored(2, 10), 0.2) is None
    assert run_error_problem(RunResult(manifest=_manifest(), outputs=[], scores=[]), 0.2) is None


def _power_config(tmp_path: Path, max_drop: float) -> Path:
    suite = yaml.safe_load((FIXTURES / "kasauti.yaml").read_text(encoding="utf-8"))["suites"][0]
    suite["cases"] = str(FIXTURES / "toy_cases.jsonl")
    suite["fingerprint"] = []
    suite["gate"] = {"metrics": {"answer": {"min": 0.0, "max_drop": max_drop}}}
    config = tmp_path / f"k{max_drop}.yaml"
    config.write_text(yaml.safe_dump({"suites": [suite]}), encoding="utf-8")
    return config


def _drops(text: str) -> list[float]:
    return [float(x) for x in re.findall(r"smallest detectable drop ([0-9.]+)", text)]


def test_power_counts_the_gate_tolerance(tmp_path: Path) -> None:
    runner = CliRunner()
    tight = runner.invoke(
        app, ["power", "--config", str(_power_config(tmp_path, 0.0)), "--suite", "toy"]
    )
    loose = runner.invoke(
        app, ["power", "--config", str(_power_config(tmp_path, 0.3)), "--suite", "toy"]
    )

    assert tight.exit_code == loose.exit_code == 0, tight.stderr + loose.stderr
    tight_drops, loose_drops = _drops(tight.stdout), _drops(loose.stdout)
    assert len(tight_drops) == len(loose_drops) == 3
    assert all(d >= 0.3 for d in loose_drops)
    assert all(lo > t for lo, t in zip(loose_drops, tight_drops, strict=True))
