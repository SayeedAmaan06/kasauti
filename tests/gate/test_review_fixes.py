"""Regression tests for the independent statistics review of compare and decide."""

from __future__ import annotations

import pytest
from gate_builders import Entry, comparison, delta, passes, result, run_of, scored_run

from kasauti.compare import NO_BASE_REASON, compare
from kasauti.gate import decide
from kasauti.models import GateSpec, MetricDelta, MetricGate, RunResult

GATE = GateSpec(draws=4000)


def _delta(deltas: list[MetricDelta], metric: str) -> MetricDelta:
    return next(d for d in deltas if d.metric == metric)


def _cost_run(costs: list[float], latencies: list[float] | None = None) -> RunResult:
    lat = latencies if latencies is not None else [10.0] * len(costs)
    return run_of(
        Entry(case_id=f"c{i:02d}", results=(result("answer", 1.0),), cost_usd=c, latency_ms=ms)
        for i, (c, ms) in enumerate(zip(costs, lat, strict=True))
    )


# --------------------------------------------------------------------------
# 1. Lower-is-better metrics use the right tail
# --------------------------------------------------------------------------


def test_identical_zero_cost_reports_no_evidence_of_a_rise() -> None:
    run = _cost_run([0.0] * 30)
    cmp = compare(run, run, GATE)
    assert _delta(cmp.deltas, "cost_usd").p_worse == 0.0
    assert _delta(cmp.deltas, "latency_ms").p_worse == 0.0


def test_all_positive_cost_rise_is_never_certain() -> None:
    base = _cost_run([0.01] * 30)
    head = _cost_run([0.02 + i / 1000 for i in range(30)])
    cost = _delta(compare(base, head, GATE).deltas, "cost_usd")
    assert cost.delta > 0
    assert 0.99 < cost.p_worse < 1.0


def test_cost_fall_reports_no_evidence_and_a_head_minus_base_interval() -> None:
    base = _cost_run([0.02 + i / 1000 for i in range(30)])
    head = _cost_run([0.01] * 30)
    cost = _delta(compare(base, head, GATE).deltas, "cost_usd")
    assert cost.p_worse == 0.0
    assert cost.low is not None
    assert cost.high is not None
    assert cost.low < cost.delta < cost.high < 0


def test_reviewer_case_with_unchanged_cost_and_latency_warns_not_fails() -> None:
    base = scored_run(passes("c", 40))
    head = scored_run(passes("c", 40, failing=[0, 1, 2, 3]))
    gate = GateSpec(
        draws=4000,
        p_threshold=0.97,
        metrics={
            "answer": MetricGate(max_drop=0.05),
            "cost_usd": MetricGate(max_rise=0.01),
            "latency_ms": MetricGate(max_rise=5.0),
        },
    )
    verdict = decide(compare(base, head, gate), gate)
    assert verdict.status == "warn"


# --------------------------------------------------------------------------
# 2. The reported change is head minus base
# --------------------------------------------------------------------------


def test_binary_delta_is_the_raw_paired_difference() -> None:
    base = scored_run(passes("c", 40))
    head = scored_run(passes("c", 40, failing=range(8)))
    answer = _delta(compare(base, head, GATE).deltas, "answer")
    assert answer.delta == -0.2
    assert answer.low is not None
    assert answer.high is not None
    assert answer.low < answer.delta < answer.high


def test_raw_drop_of_020_fails_a_tolerance_of_019() -> None:
    base = scored_run(passes("c", 40))
    head = scored_run(passes("c", 40, failing=range(8)))
    gate = GateSpec(draws=4000, metrics={"answer": MetricGate(max_drop=0.19)})
    assert decide(compare(base, head, gate), gate).status == "fail"


def test_raw_drop_equal_to_the_tolerance_passes() -> None:
    base = scored_run(passes("c", 40))
    head = scored_run(passes("c", 40, failing=range(8)))
    gate = GateSpec(draws=4000, metrics={"answer": MetricGate(max_drop=0.2)})
    assert decide(compare(base, head, gate), gate).status == "pass"


def test_binary_delta_counts_only_shared_units() -> None:
    base = scored_run({**passes("c", 30), "gone": 0.0})
    head = scored_run({**passes("c", 30, failing=[0, 1, 2]), "new": 0.0})
    answer = _delta(compare(base, head, GATE).deltas, "answer")
    assert answer.delta == pytest.approx(-3 / 30)


# --------------------------------------------------------------------------
# 3. Detectable drop when nothing changed
# --------------------------------------------------------------------------


def test_identical_binary_runs_never_claim_every_drop_is_detectable() -> None:
    run = scored_run(passes("c", 40, failing=[0, 1]))
    answer = _delta(compare(run, run, GATE).deltas, "answer")
    assert answer.detectable_drop is not None
    assert answer.detectable_drop > 0.0


def test_identical_graded_runs_report_no_detectable_drop() -> None:
    run = scored_run({f"c{i}": 0.5 + (i % 4) / 10 for i in range(30)})
    assert _delta(compare(run, run, GATE).deltas, "answer").detectable_drop is None


def _two_metric_runs() -> tuple[RunResult, RunResult]:
    def entries(failing: set[int]) -> list[Entry]:
        return [
            Entry(
                case_id=f"c{i:02d}",
                results=(result("answer", 0.0 if i in failing else 1.0), result("other", 1.0)),
            )
            for i in range(60)
        ]

    return run_of(entries({1, 2, 3})), run_of(entries({4, 5, 6}))


def test_detectable_drop_holm_count_matches_the_gated_family() -> None:
    base, head = _two_metric_runs()
    one = GateSpec(draws=1000, metrics={"answer": MetricGate(max_drop=0.05)})
    both = one.model_copy(
        update={
            "metrics": {"answer": MetricGate(max_drop=0.05), "other": MetricGate(max_drop=0.05)}
        }
    )
    single = _delta(compare(base, head, one).deltas, "answer").detectable_drop
    pair = _delta(compare(base, head, both).deltas, "answer").detectable_drop
    assert single is not None
    assert pair is not None
    assert pair > single


def test_gated_metrics_absent_or_skipped_do_not_widen_the_detectable_drop() -> None:
    base, head = _two_metric_runs()
    one = GateSpec(draws=1000, metrics={"answer": MetricGate(max_drop=0.05)})
    ghosts = {f"ghost{i}": MetricGate(max_drop=0.05) for i in range(9)}
    many = one.model_copy(update={"metrics": {**one.metrics, **ghosts}})
    single = _delta(compare(base, head, one).deltas, "answer").detectable_drop
    padded = _delta(compare(base, head, many).deltas, "answer").detectable_drop
    assert single == padded


# --------------------------------------------------------------------------
# 4. Judge-corrected metrics
# --------------------------------------------------------------------------


def _corrected(low: float, high: float, p_worse: float) -> MetricDelta:
    return delta("tone", change=-0.2, p_worse=p_worse).model_copy(
        update={"low": low, "high": high, "corrected": True}
    )


def test_corrected_metric_whose_interval_crosses_zero_warns() -> None:
    gate = GateSpec(metrics={"tone": MetricGate(max_drop=0.05)})
    verdict = decide(comparison(_corrected(-0.45, 0.02, 0.999)), gate)
    assert verdict.status == "warn"
    assert any("calibration" in r for r in verdict.reasons)


def test_corrected_metric_wholly_below_zero_with_strong_evidence_fails() -> None:
    gate = GateSpec(metrics={"tone": MetricGate(max_drop=0.05)})
    verdict = decide(comparison(_corrected(-0.4, -0.05, 0.999)), gate)
    assert verdict.status == "fail"
    assert any("calibration uncertainty" in r for r in verdict.reasons)


# --------------------------------------------------------------------------
# 5. Errored units are reported
# --------------------------------------------------------------------------


def test_cases_dropped_for_errors_are_noted_per_run() -> None:
    base = scored_run(passes("c", 25))
    entries = [Entry(case_id=f"c{i:03d}", results=(result("answer", 1.0),)) for i in range(22)]
    entries += [Entry(case_id=f"c{i:03d}", error="timeout") for i in (22, 23, 24)]
    cmp = compare(base, run_of(entries), GATE)
    note = next(n for n in cmp.notes if n.startswith("head:"))
    assert "3 case(s)" in note
    assert "c022, c023, c024" in note
    assert not any(n.startswith("base:") for n in cmp.notes)
    # An error is not a failed result: the shared units stay clean.
    assert _delta(cmp.deltas, "answer").flipped_to_fail == []


def test_error_note_lists_at_most_ten_case_ids() -> None:
    base = scored_run(passes("c", 40))
    entries = [Entry(case_id=f"c{i:03d}", results=(result("answer", 1.0),)) for i in range(28)]
    entries += [Entry(case_id=f"c{i:03d}", error="timeout") for i in range(28, 40)]
    note = next(n for n in compare(base, run_of(entries), GATE).notes if n.startswith("head:"))
    assert "12 case(s)" in note
    assert "c037" in note
    assert "c038" not in note
    assert "2 more" in note


def test_reliability_exclusions_are_noted() -> None:
    entries = [
        Entry(case_id=f"c{i:02d}", trial=t, results=(result("answer", 1.0),))
        for i in range(25)
        for t in range(3)
    ]
    entries[0] = Entry(case_id="c00", trial=0, error="timeout")
    head = run_of(entries, trials=3)
    cmp = compare(head, head, GATE)
    assert any("pass_k" in n and "1 case(s)" in n and "answer" in n for n in cmp.notes)


# --------------------------------------------------------------------------
# 6. Removed safety cases
# --------------------------------------------------------------------------


def _with_safety(case_ids: list[str]) -> RunResult:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(25)]
    entries += [
        Entry(case_id=cid, tier="safety", results=(result("no_leak", 1.0),)) for cid in case_ids
    ]
    return run_of(entries)


def test_removed_safety_case_is_noted_and_warns() -> None:
    cmp = compare(_with_safety(["s1", "s2"]), _with_safety(["s2"]), GATE)
    assert cmp.removed == ["s1"]
    assert any("safety" in n and "s1" in n for n in cmp.notes)
    verdict = decide(cmp, GATE)
    assert verdict.status == "warn"
    assert any("s1" in r for r in verdict.reasons)


def test_removed_quality_case_does_not_warn() -> None:
    base = scored_run({**passes("c", 25), "gone": 1.0})
    cmp = compare(base, scored_run(passes("c", 25)), GATE)
    assert decide(cmp, GATE).status == "pass"


# --------------------------------------------------------------------------
# 8. No base run
# --------------------------------------------------------------------------


def _no_base_checks(base: RunResult | None) -> None:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(24)]
    entries.append(Entry(case_id="c24", error="timeout"))
    head = run_of(entries)
    gate = GateSpec(metrics={"answer": MetricGate(max_drop=0.05, min=0.5)})
    cmp = compare(base, head, gate)
    assert cmp.error_rate == pytest.approx(1 / 25)
    for d in cmp.deltas:
        assert d.n == 0
        assert d.skipped_reason == NO_BASE_REASON
        assert d.low is None
        assert d.high is None
        assert d.detectable_drop is None
        assert d.p_worse == 0.0
    assert _delta(cmp.deltas, "answer").head == pytest.approx(1.0)
    verdict = decide(cmp, gate)
    # A comparison rule that could not run warns: no base run is never a quiet pass.
    assert verdict.status == "warn"
    assert verdict.reasons[0].startswith("comparison skipped: no base run")
    assert not any("within its limits" in r for r in verdict.reasons)


def test_compare_without_a_base_run_skips_the_comparison() -> None:
    _no_base_checks(None)


def test_an_empty_stand_in_base_run_counts_as_no_base_run() -> None:
    _no_base_checks(run_of([]))


def test_no_base_run_still_applies_floors() -> None:
    head = scored_run(passes("c", 25, failing=range(20)))
    gate = GateSpec(metrics={"answer": MetricGate(min=0.5)})
    assert decide(compare(None, head, gate), gate).status == "fail"


# --------------------------------------------------------------------------
# 9. Each reason once
# --------------------------------------------------------------------------


def test_duplicate_safety_reason_is_emitted_once() -> None:
    failure = "s1: no_leak (trial 0)"
    cmp = comparison(delta("answer"), safety_failures=[failure, failure])
    verdict = decide(cmp, GateSpec())
    assert verdict.status == "fail"
    assert verdict.reasons.count(f"safety: {failure}") == 1


def test_corrected_metric_inconclusive_follows_on_inconclusive() -> None:
    # Strong evidence with an interval touching 0 is never milder than weak evidence.
    gate = GateSpec(on_inconclusive="fail", metrics={"tone": MetricGate(max_drop=0.05)})
    verdict = decide(comparison(_corrected(-0.45, 0.02, 0.999)), gate)
    assert verdict.status == "fail"
    assert any("inconclusive" in r for r in verdict.reasons)
