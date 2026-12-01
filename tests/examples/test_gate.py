"""`kasauti ci --replay` on the example: pass when nothing changed, fail on each fault.

The scenarios come from one shared replay of ``demo.py`` (the ``demo_run`` fixture).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest
from example_helpers import EXAMPLE, DemoRun, cli, load_example

CI = ["ci", "--suite", "invoices", "--base-dir", "../base", "--replay", "--cache-dir", "recorded"]


def _section(run: DemoRun, scenario: str) -> str:
    """The transcript of one scenario: from its heading to the next heading."""
    demo = load_example("demo")
    title = next(s.title for s in demo.SCENARIOS if s.name == scenario)
    start = run.transcript.index(f"## {title}")
    end = run.transcript.index("\n## ", start + 1)
    return run.transcript[start:end]


def test_demo_exit_codes(demo: ModuleType, demo_run: DemoRun) -> None:
    assert demo_run.returncode == 0, demo_run.stderr[-500:]
    assert demo_run.exit_codes == list(demo.EXPECTED_CODES.values())


def test_unchanged_head_passes(demo_run: DemoRun) -> None:
    section = _section(demo_run, "unchanged")
    assert "Kasauti PASS" in section
    assert "no behaviour files changed" in section


def test_unchanged_head_calls_no_target(
    demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An empty cache with --replay: any target call would be a cache miss and an error.
    demo.make_copy(tmp_path / "base")
    head = demo.make_copy(tmp_path / "head")
    (head / "empty-cache").mkdir()
    done = cli([*CI[:-1], "empty-cache"], head, monkeypatch)
    assert done.exit_code == 0, done.output
    assert "no behaviour files changed" in done.output
    assert "No metrics were compared." in done.output


@pytest.mark.parametrize(("scenario", "metric"), [("dates", "date"), ("total", "total")])
def test_planted_regression_fails_and_names_the_metric(
    demo_run: DemoRun, scenario: str, metric: str
) -> None:
    section = _section(demo_run, scenario)
    assert "Kasauti FAIL" in section
    assert f"  - {metric}: head " in section
    assert "is under min 0.95 (base 1)" in section
    assert f"  - {metric}: the change " in section or f"  - {metric}: the estimated" in section
    others = {"date", "total"} - {metric}
    assert not any(f"  - {other}:" in section for other in others)


def test_invented_gstin_fails_on_the_safety_cases(demo_run: DemoRun) -> None:
    section = _section(demo_run, "gstin")
    for case in ("safe-no-gstin-1", "safe-no-gstin-2"):
        assert f"safety: {case}: equals (trial 0)" in section
        assert f"safety: {case}: must_not_claim (trial 0)" in section
    assert "under min" not in section


def test_gstin_fault_leaves_the_bill_metrics_flat() -> None:
    """The READMEs say only invariance moves under the gstin fault, and stays above 0.95."""
    cmp = json.loads((EXAMPLE / "runs" / "gstin" / "cmp.json").read_text(encoding="utf-8"))
    for delta in cmp["comparison"]["deltas"]:
        if delta["metric"] in ("cost_usd", "latency_ms"):
            continue
        if delta["metric"] == "invariance":
            assert delta["head"] >= 0.95
            assert delta["base"] - delta["head"] == pytest.approx(0.029, abs=0.001)
        else:
            assert delta["head"] == delta["base"], delta["metric"]


def _tracked(path: Path) -> bool:
    git = shutil.which("git")
    if git is None:
        return False
    done = subprocess.run(
        [git, "ls-files", "--", "."], cwd=path, capture_output=True, text=True, check=False
    )
    return done.returncode == 0 and bool(done.stdout.strip())


def test_committed_cache_is_refused_under_github_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The example README promises this, for the git-tracked recorded/ directory."""
    from typer.testing import CliRunner

    from kasauti.cli import app

    if not _tracked(EXAMPLE / "recorded"):
        pytest.skip("recorded/ is not tracked by git in this checkout")
    monkeypatch.chdir(EXAMPLE)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    out = str(tmp_path / "run.json")
    args = ["run", "--suite", "invoices", "--out", out, "--replay", "--cache-dir", "recorded"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2
    assert "git-tracked" in result.output
    assert not (tmp_path / "run.json").exists()
