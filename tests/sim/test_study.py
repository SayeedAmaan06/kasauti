"""The quick study reruns to the committed bytes, whatever the worker count."""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
from sim.grid import FULL, QUICK

from sim import study

SIM = Path(study.__file__).resolve().parent
COMMITTED = SIM / "results_quick.json"


def _committed_minor() -> str:
    return str(json.loads(COMMITTED.read_text(encoding="utf-8"))["meta"]["python"])


def test_quick_study_reproduces_the_committed_file(tmp_path: Path) -> None:
    minor = f"{sys.version_info.major}.{sys.version_info.minor}"
    if minor != _committed_minor():
        pytest.skip(f"results_quick.json was made on Python {_committed_minor()}, not {minor}")
    # Four workers: test_worker_count_does_not_change_the_result shows the count is inert.
    assert study.main(["--quick", "--workers", "4", "--out", str(tmp_path)]) == 0
    fresh = (tmp_path / "results_quick.json").read_text(encoding="utf-8")
    assert fresh == COMMITTED.read_text(encoding="utf-8")
    assert (tmp_path / "results_quick.md").read_text(encoding="utf-8").startswith("# Gate")


def test_worker_count_does_not_change_the_result() -> None:
    tiny = replace(
        QUICK,
        sizes=(30,),
        drops=(Fraction(0),),
        reps=300,
        suite_reps=100,
        metric_counts=(5,),
        verify_per_size=2,
    )
    assert study.dump(study.run(tiny, 1)) == study.dump(study.run(tiny, 2))


def test_full_grid_covers_the_brief() -> None:
    assert FULL.sizes == (30, 50, 100, 300)
    assert {float(d) for d in FULL.drops} == {0.0, 0.02, 0.05, 0.10}
    assert {0.0, 0.02, 0.05} <= set(FULL.max_drops)
    assert FULL.metric_counts == (1, 5, 10, 20)
    assert Fraction(0) in FULL.shares
    assert len(FULL.shares) >= 2
    assert min(FULL.discordances) <= Fraction(5, 100)
    assert len(FULL.discordances) >= 2
    assert FULL.reps >= 5000
    assert FULL.suite_reps >= 5000
    assert FULL.verify_per_size >= 2000


def test_grid_refuses_a_grid_without_the_current_threshold() -> None:
    with pytest.raises(ValueError, match="current threshold"):
        replace(QUICK, thresholds=(0.97,))
    with pytest.raises(ValueError, match="true drop of 0"):
        replace(QUICK, drops=(Fraction(1, 20),))
