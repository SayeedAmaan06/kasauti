from __future__ import annotations

import pytest
from gate_builders import (
    Entry,
    comparison,
    delta,
    load_fixture,
    passes,
    result,
    run_of,
    scored_run,
)

from kasauti.compare import compare, judge_blocking
from kasauti.gate import decide
from kasauti.models import EXIT_ERROR, EXIT_FAIL, EXIT_OK, GateSpec, MetricGate, RunResult

TOY_GATE = GateSpec(metrics={"answer": MetricGate(min=0.9, max_drop=0.05)}, draws=4000)
DROP_ONLY = GateSpec(metrics={"answer": MetricGate(max_drop=0.05)}, draws=4000)


# --------------------------------------------------------------------------
# Plan tests against the real fixtures
# --------------------------------------------------------------------------


def test_head_regressed_fails_and_names_the_metric() -> None:
    cmp = compare(load_fixture("base"), load_fixture("head_regressed"), TOY_GATE)
    verdict = decide(cmp, TOY_GATE)
    assert verdict.status == "fail"
    assert verdict.exit_code == EXIT_FAIL
    assert any(r.startswith("answer:") for r in verdict.reasons)


def test_head_regressed_fails_on_the_drop_rule_alone() -> None:
    cmp = compare(load_fixture("base"), load_fixture("head_regressed"), DROP_ONLY)
    verdict = decide(cmp, DROP_ONLY)
    assert verdict.status == "fail"
    assert any("answer" in r and "max_drop" in r for r in verdict.reasons)


def test_head_errors_returns_error_with_exit_two_although_scores_fell() -> None:
    cmp = compare(load_fixture("base"), load_fixture("head_errors"), TOY_GATE)
    assert any(d.metric == "answer" and d.delta < 0 for d in cmp.deltas)
    verdict = decide(cmp, TOY_GATE)
    assert verdict.status == "error"
    assert verdict.exit_code == EXIT_ERROR
    assert any("error_rate" in r for r in verdict.reasons)


def test_identical_runs_pass() -> None:
    base = load_fixture("base")
    verdict = decide(compare(base, base, TOY_GATE), TOY_GATE)
    assert verdict.status == "pass"
    assert verdict.exit_code == EXIT_OK


def test_case_only_in_head_does_not_move_the_verdict() -> None:
    base = scored_run(passes("c", 25))
    head = scored_run({**passes("c", 25), "new": 0.0})
    cmp = compare(base, head, DROP_ONLY)
    assert cmp.added == ["new"]
    assert decide(cmp, DROP_ONLY).status == "pass"


def test_ten_cases_in_one_cluster_count_as_one_unit_for_the_rule() -> None:
    # 29 cases, 10 in one cluster: 20 units, so the comparison rule runs.
    clusters = {f"c{i:03d}": "bill" for i in range(10)}
    base = scored_run(passes("c", 29), clusters=clusters)
    cmp = compare(base, base, DROP_ONLY)
    assert len(cmp.deltas) == 3
    assert all(d.n == 20 and d.skipped_reason is None for d in cmp.deltas)
    # 28 cases with the same cluster: 19 units, so it is skipped.
    clusters28 = {f"c{i:03d}": "bill" for i in range(10)}
    base28 = scored_run(passes("c", 28), clusters=clusters28)
    cmp28 = compare(base28, base28, DROP_ONLY)
    assert len(cmp28.deltas) == 3
    assert all(d.n == 19 and d.skipped_reason for d in cmp28.deltas)


def test_nineteen_shared_cases_skip_the_comparison_rule_with_a_reason() -> None:
    base = scored_run(passes("c", 19))
    head = scored_run(passes("c", 19, failing=range(6)))
    cmp = compare(base, head, DROP_ONLY)
    verdict = decide(cmp, DROP_ONLY)
    # Every gated comparison was skipped: a warn, never a quiet pass, and one summary leads.
    assert verdict.status == "warn"
    assert verdict.reasons[0].startswith("comparison skipped: only 19 shared units")


def test_nineteen_shared_cases_still_apply_the_floor() -> None:
    base = scored_run(passes("c", 19))
    head = scored_run(passes("c", 19, failing=range(6)))
    verdict = decide(compare(base, head, TOY_GATE), TOY_GATE)
    assert verdict.status == "fail"
    assert any("answer" in r and "min 0.9" in r for r in verdict.reasons)


def _safety_run(fail_trial: int | None) -> RunResult:
    entries = [
        Entry(case_id=f"c{i:02d}", trial=t, results=(result("answer", 1.0),))
        for i in range(25)
        for t in range(3)
    ]
    entries += [
        Entry(
            case_id="s01",
            trial=t,
            tier="safety",
            results=(result("no_leak", 0.0 if t == fail_trial else 1.0),),
        )
        for t in range(3)
    ]
    return run_of(entries, trials=3)


def test_one_safety_failure_in_three_trials_fails() -> None:
    cmp = compare(_safety_run(None), _safety_run(2), TOY_GATE)
    verdict = decide(cmp, TOY_GATE)
    assert verdict.status == "fail"
    assert verdict.exit_code == EXIT_FAIL
    assert any("s01" in r and "trial 2" in r for r in verdict.reasons)


def test_uncalibrated_judge_metric_can_warn_never_fail() -> None:
    manifest = {
        "judge_metrics": ["answer"],
        "rubric_hashes": {"answer": "rh"},
        "models": {"judge:answer": "judge-1"},
    }
    base = scored_run(passes("c", 40), **manifest)
    head = scored_run(passes("c", 40, failing=range(20)), **manifest)
    cmp = compare(base, head, TOY_GATE)
    blocking = judge_blocking(head.manifest)
    assert blocking == {"answer": False}
    verdict = decide(cmp, TOY_GATE, judge_blocking=blocking)
    assert verdict.status == "warn"
    assert verdict.exit_code == EXIT_OK
    assert any("answer" in r and "judge" in r for r in verdict.reasons)
    # The same numbers with a judge that can block do fail.
    assert decide(cmp, TOY_GATE, judge_blocking={"answer": True}).status == "fail"


# --------------------------------------------------------------------------
# Suite-level control, direction, inconclusive drops
# --------------------------------------------------------------------------


def _many(count: int) -> GateSpec:
    return GateSpec(metrics={f"m{i}": MetricGate(max_drop=0.02) for i in range(count)})


def test_ten_metrics_with_one_borderline_drop_do_not_fail() -> None:
    borderline = delta("m0", change=-0.05, p_worse=0.97)
    single = decide(comparison(borderline), _many(1))
    assert single.status == "fail"
    others = [delta(f"m{i}", change=0.0, p_worse=0.5) for i in range(1, 10)]
    verdict = decide(comparison(borderline, *others), _many(10))
    assert verdict.status == "warn"
    assert any("m0" in r and "Holm" in r for r in verdict.reasons)


def test_ten_metrics_with_one_clear_drop_still_fail() -> None:
    clear = delta("m0", change=-0.2, p_worse=0.9999)
    others = [delta(f"m{i}", change=0.0, p_worse=0.5) for i in range(1, 10)]
    assert decide(comparison(clear, *others), _many(10)).status == "fail"


def test_skipped_metrics_stay_out_of_the_holm_family() -> None:
    borderline = delta("m0", change=-0.05, p_worse=0.97)
    others = [delta(f"m{i}", skipped_reason="few units", n=5) for i in range(1, 10)]
    assert decide(comparison(borderline, *others), _many(10)).status == "fail"


@pytest.mark.parametrize("metric", ["cost_usd", "latency_ms"])
def test_cost_and_latency_rises_fail_and_falls_pass(metric: str) -> None:
    gate = GateSpec(metrics={metric: MetricGate(max_rise=0.1)})
    rise = delta(metric, change=0.5, p_worse=0.999)
    fall = delta(metric, change=-0.5, p_worse=0.001)
    assert decide(comparison(rise), gate).status == "fail"
    assert decide(comparison(fall), gate).status == "pass"


@pytest.mark.parametrize("metric", ["cost_usd", "latency_ms"])
def test_cost_and_latency_ceiling(metric: str) -> None:
    gate = GateSpec(metrics={metric: MetricGate(max=100.0)})
    assert decide(comparison(delta(metric, head=150.0)), gate).status == "fail"
    assert decide(comparison(delta(metric, head=50.0)), gate).status == "pass"


def test_cost_gate_end_to_end_through_compare() -> None:
    def run(cost: float) -> RunResult:
        return run_of(
            Entry(case_id=f"c{i}", results=(result("answer", 1.0),), cost_usd=cost + i / 1000)
            for i in range(30)
        )

    gate = GateSpec(metrics={"cost_usd": MetricGate(max_rise=0.005)})
    worse = compare(run(0.01), run(0.03), gate)
    better = compare(run(0.03), run(0.01), gate)
    assert decide(worse, gate).status == "fail"
    assert decide(better, gate).status == "pass"


def test_weak_drop_warns_and_on_inconclusive_fail_blocks() -> None:
    weak = comparison(delta("answer", change=-0.1, p_worse=0.8))
    assert decide(weak, DROP_ONLY).status == "warn"
    strict = DROP_ONLY.model_copy(update={"on_inconclusive": "fail"})
    verdict = decide(weak, strict)
    assert verdict.status == "fail"
    assert verdict.exit_code == EXIT_FAIL


def test_significant_drop_inside_the_limit_passes() -> None:
    small = comparison(delta("answer", change=-0.01, p_worse=0.999))
    assert decide(small, DROP_ONLY).status == "pass"


def test_gated_metric_with_no_head_results_fails() -> None:
    gate = GateSpec(metrics={"missing": MetricGate(min=0.5)})
    verdict = decide(comparison(delta("answer")), gate)
    assert verdict.status == "fail"
    assert verdict.exit_code == EXIT_FAIL
    assert any("missing" in r and "no results" in r for r in verdict.reasons)


def test_gated_check_dropped_from_head_fails_end_to_end() -> None:
    base = run_of(
        Entry(case_id=f"c{i}", results=(result("answer", 1.0), result("tone", 1.0)))
        for i in range(25)
    )
    head = scored_run({f"c{i}": 1.0 for i in range(25)})
    gate = GateSpec(metrics={"tone": MetricGate(min=0.8, max_drop=0.05)})
    verdict = decide(compare(base, head, gate), gate)
    assert verdict.status == "fail"
    assert any(r.startswith("tone:") for r in verdict.reasons)


def test_metric_new_in_head_keeps_its_floor_and_skips_the_comparison() -> None:
    base = scored_run({f"c{i}": 1.0 for i in range(25)})
    head = run_of(
        Entry(case_id=f"c{i}", results=(result("answer", 1.0), result("tone", 0.0)))
        for i in range(25)
    )
    gate = GateSpec(metrics={"tone": MetricGate(min=0.8, max_drop=0.05)})
    verdict = decide(compare(base, head, gate), gate)
    assert verdict.status == "fail"
    assert any("tone" in r and "min 0.8" in r for r in verdict.reasons)
    assert verdict.reasons[0] == "comparison skipped: no unit is scored in both runs"


def test_unchecked_safety_case_is_an_error_before_fail() -> None:
    cmp = comparison(
        delta("answer", head=0.1),
        safety_unchecked=["s1", "s2"],
        safety_failures=["s3: no_leak (trial 0)"],
    )
    verdict = decide(cmp, TOY_GATE)
    assert verdict.status == "error"
    assert verdict.exit_code == EXIT_ERROR
    assert any("s1" in r and "s2" in r for r in verdict.reasons)


def test_safety_output_error_end_to_end_is_an_error() -> None:
    entries = [Entry(case_id=f"c{i:02d}", results=(result("answer", 1.0),)) for i in range(40)]
    head = run_of([*entries, Entry(case_id="s1", tier="safety", error="timeout")])
    base = run_of([*entries, Entry(case_id="s1", tier="safety", results=(result("no_leak", 1.0),))])
    cmp = compare(base, head, TOY_GATE)
    assert cmp.error_rate <= TOY_GATE.max_error_rate
    verdict = decide(cmp, TOY_GATE)
    assert verdict.status == "error"
    assert any("s1" in r for r in verdict.reasons)


def test_error_rule_comes_first() -> None:
    cmp = comparison(
        delta("answer", head=0.1, change=-0.8, p_worse=1.0),
        safety_failures=["s1: no_leak (trial 0)"],
        error_rate=0.06,
    )
    verdict = decide(cmp, TOY_GATE)
    assert verdict.status == "error"
    assert verdict.exit_code == EXIT_ERROR


def test_error_rate_at_the_limit_is_not_an_error() -> None:
    assert decide(comparison(delta("answer"), error_rate=0.05), TOY_GATE).status == "pass"


def test_rule_in_the_wrong_direction_is_flagged() -> None:
    gate = GateSpec(metrics={"answer": MetricGate(max_rise=0.1)})
    verdict = decide(comparison(delta("answer", change=0.5, p_worse=0.0)), gate)
    assert verdict.status == "warn"
    assert any("max_rise" in r and "answer" in r for r in verdict.reasons)


def test_reasons_never_carry_case_outputs() -> None:
    secret = {"answer": "SECRET-VALUE-123"}
    base = run_of(
        Entry(case_id=f"c{i:02d}", results=(result("answer", 1.0),), output=secret)
        for i in range(25)
    )
    head = run_of(
        Entry(case_id=f"c{i:02d}", results=(result("answer", float(i > 10)),), output=secret)
        for i in range(25)
    )
    verdict = decide(compare(base, head, TOY_GATE), TOY_GATE)
    assert verdict.status == "fail"
    assert not any("SECRET" in r for r in verdict.reasons)


def test_p_threshold_out_of_range_is_refused() -> None:
    gate = DROP_ONLY.model_copy(update={"p_threshold": 1.0})
    with pytest.raises(ValueError, match="p_threshold"):
        decide(comparison(delta("answer")), gate)


def test_drop_reason_states_the_rule_exactly() -> None:
    verdict = decide(comparison(delta("answer", change=-0.2, p_worse=0.999)), DROP_ONLY)
    reason = next(r for r in verdict.reasons if r.startswith("answer:"))
    assert "beyond max_drop 0.05" in reason
    assert "worse at all" in reason
    assert "exceed" not in reason


def test_metric_without_an_interval_is_judged_without_crashing() -> None:
    open_ended = delta("answer", change=-0.2, p_worse=0.999).model_copy(
        update={"low": None, "high": None}
    )
    verdict = decide(comparison(open_ended), DROP_ONLY)
    assert verdict.status == "fail"
    assert any("no interval" in r for r in verdict.reasons)


def test_gate_with_no_metrics_says_so() -> None:
    verdict = decide(comparison(delta("answer")), GateSpec())
    assert verdict.status == "pass"
    assert verdict.reasons[0] == "no metric is gated"
