"""Seams between compare, gate and the command line: public helpers and contract fields."""

from __future__ import annotations

import pytest
from gate_builders import Entry, passes, result, run_of, scored_run

from kasauti.compare import (
    NO_BASE_REASON,
    REMOVED_SAFETY_NOTE,
    compare,
    detect_threshold,
    planned_detectable_drop,
)
from kasauti.gate import decide
from kasauti.models import Calibration, Comparison, GateSpec, MetricGate, RunResult
from kasauti.stats.power import detectable_drop

GATE = GateSpec(draws=4000, metrics={"answer": MetricGate(max_drop=0.05)})


def _with_safety(case_ids: list[str]) -> RunResult:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(25)]
    entries += [
        Entry(case_id=cid, tier="safety", results=(result("no_leak", 1.0),)) for cid in case_ids
    ]
    return run_of(entries)


# --------------------------------------------------------------------------
# detect_threshold and planned_detectable_drop
# --------------------------------------------------------------------------


def test_detect_threshold_divides_alpha_by_the_family_size() -> None:
    gate = GateSpec(p_threshold=0.95)
    assert detect_threshold(gate, 1) == pytest.approx(0.95)
    assert detect_threshold(gate, 5) == pytest.approx(0.99)
    assert detect_threshold(gate, 0) == pytest.approx(0.95)


def test_planned_drop_uses_the_metric_tolerance_and_the_whole_family() -> None:
    gate = GateSpec(
        metrics={"a": MetricGate(max_drop=0.05), "b": MetricGate(max_drop=0.0), "c": MetricGate()}
    )
    got = planned_detectable_drop(200, 0.1, gate, "a")
    want = detectable_drop(
        200, 0.1, power=0.8, seed=gate.seed, p_threshold=detect_threshold(gate, 2), max_drop=0.05
    )
    assert got == pytest.approx(want)


def test_planned_drop_is_none_when_the_suite_is_too_small() -> None:
    assert planned_detectable_drop(3, 0.1, GATE, "answer") is None


def test_planned_drop_matches_what_compare_reports_for_a_binary_metric() -> None:
    base = scored_run(passes("c", 200, failing=range(10)))
    head = scored_run(passes("c", 200, failing=range(5, 15)))
    d = compare(base, head, GATE).deltas[0]
    discordance = (10 + 1) / (200 + 2)  # observed discordant units, smoothed as compare does
    assert d.detectable_drop == pytest.approx(
        planned_detectable_drop(200, discordance, GATE, "answer")
    )


def test_planned_drop_scales_a_calibrated_judge_metric() -> None:
    cal = Calibration(q0=0.9, q1=0.9, n0=60, n1=60, rubric_hash="h", model="m", threshold=1.0)
    plain = planned_detectable_drop(300, 0.1, GATE, "answer")
    judged = planned_detectable_drop(300, 0.1, GATE, "answer", calibration=cal)
    assert plain is not None
    assert judged is not None
    assert judged > plain  # J = 0.8 widens what the suite can see


# --------------------------------------------------------------------------
# safety_removed is the contract, the note is for the report
# --------------------------------------------------------------------------


def test_compare_fills_safety_removed_and_keeps_the_note() -> None:
    cmp = compare(_with_safety(["s1", "s2"]), _with_safety(["s2"]), GATE)
    assert cmp.safety_removed == ["s1"]
    assert any(n.startswith(REMOVED_SAFETY_NOTE) for n in cmp.notes)


def test_decide_warns_from_safety_removed_not_from_a_note() -> None:
    clean = compare(scored_run(passes("c", 25)), scored_run(passes("c", 25)), GATE)
    cmp = clean.model_copy(update={"safety_removed": ["s1"]})
    verdict = decide(cmp, GATE)
    assert verdict.status == "warn"
    assert any("s1" in r for r in verdict.reasons)


def test_a_note_that_merely_looks_like_a_removal_does_not_warn() -> None:
    clean = compare(scored_run(passes("c", 25)), scored_run(passes("c", 25)), GATE)
    cmp = clean.model_copy(update={"notes": [f"{REMOVED_SAFETY_NOTE}: s9 ran in base"]})
    assert decide(cmp, GATE).status == "pass"


# --------------------------------------------------------------------------
# Skipped metrics carry no regression-looking figures
# --------------------------------------------------------------------------


def _assert_quiet(cmp: Comparison) -> None:
    for d in cmp.deltas:
        assert d.skipped_reason is not None
        assert d.low is None
        assert d.high is None
        assert d.detectable_drop is None


def test_no_base_run_skips_every_metric_consistently() -> None:
    cmp = compare(None, scored_run(passes("c", 25, failing=range(10))), GATE)
    _assert_quiet(cmp)
    d = cmp.deltas[0]
    assert d.skipped_reason == NO_BASE_REASON
    assert d.n == 0
    assert d.delta == 0.0
    assert d.p_worse == 0.0


def test_under_min_shared_units_keeps_n_but_drops_the_interval() -> None:
    gate = GATE.model_copy(update={"min_shared_cases": 20})
    base = scored_run(passes("c", 10))
    head = scored_run(passes("c", 10, failing=range(5)))
    cmp = compare(base, head, gate)
    _assert_quiet(cmp)
    d = cmp.deltas[0]
    assert d.n == 10
    assert d.skipped_reason == "only 10 shared units (need 20)"
