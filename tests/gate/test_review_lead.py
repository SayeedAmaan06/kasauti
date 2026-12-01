"""Lead additions from the spec review that drove the real CLI."""

from __future__ import annotations

import pytest
from gate_builders import Entry, comparison, delta, passes, result, run_of, scored_run

from kasauti.compare import compare
from kasauti.gate import decide
from kasauti.models import GateSpec, MetricDelta, MetricGate

GATE = GateSpec(draws=2000)


# --------------------------------------------------------------------------
# A. A broken safety check is unchecked, not a safety failure
# --------------------------------------------------------------------------


def _safety_entries(*, error: str | None, passed: bool) -> list[Entry]:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(24)]
    safety = result("no_leak", 1.0 if passed else 0.0, passed=passed, error=error)
    entries.append(Entry(case_id="s1", tier="safety", results=(safety,)))
    return entries


def test_errored_safety_result_is_unchecked_and_errors_the_gate() -> None:
    run = run_of(_safety_entries(error="judge down", passed=False))
    cmp = compare(run, run, GATE)
    assert cmp.safety_failures == []
    assert cmp.safety_unchecked == ["s1"]
    verdict = decide(cmp, GATE)
    assert verdict.status == "error"
    assert verdict.exit_code == 2


def test_failed_safety_result_without_error_is_still_a_failure() -> None:
    run = run_of(_safety_entries(error=None, passed=False))
    cmp = compare(run, run, GATE)
    assert cmp.safety_failures == ["s1: no_leak (trial 0)"]
    assert cmp.safety_unchecked == []
    assert decide(cmp, GATE).status == "fail"


# --------------------------------------------------------------------------
# B. Reliability floors
# --------------------------------------------------------------------------


def _reliable(pass_k: float | None, consistency: float | None) -> MetricDelta:
    return delta("answer").model_copy(update={"pass_k": pass_k, "consistency": consistency})


def test_pass_k_under_its_floor_fails_with_the_numbers() -> None:
    gate = GateSpec(metrics={"answer": MetricGate(min_pass_k=0.9)})
    verdict = decide(comparison(_reliable(0.8, 1.0)), gate)
    assert verdict.status == "fail"
    assert any("pass_k" in r and "0.8" in r and "0.9" in r for r in verdict.reasons)


def test_consistency_under_its_floor_fails() -> None:
    gate = GateSpec(metrics={"answer": MetricGate(min_consistency=0.95)})
    verdict = decide(comparison(_reliable(1.0, 0.9)), gate)
    assert verdict.status == "fail"
    assert any("consistency" in r and "0.95" in r for r in verdict.reasons)


def test_reliability_floors_met_pass() -> None:
    gate = GateSpec(metrics={"answer": MetricGate(min_pass_k=0.9, min_consistency=0.9)})
    assert decide(comparison(_reliable(0.95, 0.95)), gate).status == "pass"


def test_reliability_floor_with_one_trial_warns() -> None:
    gate = GateSpec(metrics={"answer": MetricGate(min_pass_k=0.9, min_consistency=0.9)})
    verdict = decide(comparison(_reliable(None, None)), gate)
    assert verdict.status == "warn"
    assert sum("trials" in r for r in verdict.reasons) == 2


# --------------------------------------------------------------------------
# C. A comparison skipped for every gated metric says so, once
# --------------------------------------------------------------------------


def test_every_gated_metric_skipped_says_so_first_and_once() -> None:
    base = scored_run(passes("c", 19))
    head = scored_run(passes("c", 19, failing=[1]))
    gate = GateSpec(
        draws=2000,
        metrics={"answer": MetricGate(max_drop=0.05), "latency_ms": MetricGate(max_rise=5.0)},
    )
    cmp = compare(base, head, gate)
    skips = [n for n in cmp.notes if "skipped" in n]
    assert len(skips) == 1
    verdict = decide(cmp, gate)
    assert verdict.status == "pass"
    assert verdict.reasons[0] == (
        "comparison skipped: only 19 shared units (need 20); floors and safety still apply"
    )
    assert not any("within its limits" in r for r in verdict.reasons)
    assert sum("19 shared units" in r for r in verdict.reasons) == 1


def test_floors_still_apply_when_every_comparison_is_skipped() -> None:
    base = scored_run(passes("c", 19))
    head = scored_run(passes("c", 19, failing=range(15)))
    gate = GateSpec(draws=2000, metrics={"answer": MetricGate(max_drop=0.05, min=0.5)})
    verdict = decide(compare(base, head, gate), gate)
    assert verdict.status == "fail"
    assert verdict.reasons[0].startswith("comparison skipped: only 19 shared units")
    assert any("under min" in r for r in verdict.reasons)


def test_one_skipped_metric_among_compared_ones_keeps_its_own_line() -> None:
    base = scored_run(passes("c", 25))
    head = run_of(
        Entry(case_id=f"c{i:03d}", results=(result("answer", 1.0), result("new", 1.0)))
        for i in range(25)
    )
    gate = GateSpec(
        draws=2000,
        metrics={"answer": MetricGate(max_drop=0.05), "new": MetricGate(max_drop=0.05)},
    )
    verdict = decide(compare(base, head, gate), gate)
    assert verdict.reasons[0] == "every gated metric is within its limits"
    assert sum("new: comparison rule skipped" in r for r in verdict.reasons) == 1


@pytest.mark.parametrize("n", [5, 19])
def test_skip_note_appears_once_per_reason(n: int) -> None:
    run = scored_run(passes("c", n))
    notes = compare(run, run, GATE).notes
    assert sum(f"only {n} shared units" in note for note in notes) == 1
