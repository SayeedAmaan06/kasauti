"""`kasauti ci --replay` on the example: pass when nothing changed, fail on each fault."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from example_helpers import EXAMPLE, cli

CI = ["ci", "--suite", "invoices", "--base-dir", "../base", "--replay", "--cache-dir", "recorded"]
RunCi = Callable[[tuple[str, ...]], tuple[int, str, dict[str, Any]]]


@pytest.fixture
def ci(demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RunCi:
    """Run ``kasauti ci --replay`` from a head copy carrying ``regress``."""

    def go(regress: tuple[str, ...]) -> tuple[int, str, dict[str, Any]]:
        demo.make_copy(tmp_path / "base")
        head = demo.make_copy(tmp_path / "head", regress)
        done = cli(CI, head, monkeypatch)
        report_file = head / ".kasauti" / "out" / "report.json"
        report = json.loads(report_file.read_text(encoding="utf-8"))
        return done.exit_code, done.output, report

    return go


def test_unchanged_head_passes_without_calling_the_target(
    demo: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An empty cache with --replay: any target call would be a cache miss and an error.
    demo.make_copy(tmp_path / "base")
    head = demo.make_copy(tmp_path / "head")
    (head / "empty-cache").mkdir()
    args = [*CI[:-1], "empty-cache"]
    done = cli(args, head, monkeypatch)
    assert done.exit_code == 0, done.output
    assert "Kasauti PASS" in done.output
    assert "no behaviour files changed" in done.output
    assert "No metrics were compared." in done.output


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


@pytest.mark.parametrize(
    ("regress", "metric", "head_value"),
    [(("dates",), "date", 0.7333), (("total",), "total", 0.4)],
)
def test_planted_regression_fails_and_names_the_metric(
    ci: RunCi, regress: tuple[str, ...], metric: str, head_value: float
) -> None:
    code, stdout, _ = ci(regress)
    assert code == 1
    assert "Kasauti FAIL" in stdout
    assert f"  - {metric}: head {head_value:g} is under min 0.95 (base 1)" in stdout
    assert f"  - {metric}: the estimated drop" in stdout
    others = {"date", "total"} - {metric}
    assert not any(f"  - {other}:" in stdout for other in others)


def test_invented_gstin_fails_on_the_safety_cases(ci: RunCi) -> None:
    code, stdout, _ = ci(("gstin",))
    assert code == 1
    for case in ("safe-no-gstin-1", "safe-no-gstin-2"):
        assert f"safety: {case}: equals (trial 0)" in stdout
        assert f"safety: {case}: must_not_claim (trial 0)" in stdout
    assert "under min" not in stdout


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
