from __future__ import annotations

import math

import pytest
from gate_builders import Entry, load_fixture, passes, result, run_of, scored_run

from kasauti import aggregate
from kasauti.compare import compare, judge_blocking
from kasauti.gate import decide
from kasauti.judge.calibration import corrected
from kasauti.models import Calibration, Comparison, GateSpec, MetricDelta, MetricGate, RunResult

GATE = GateSpec(draws=4000)


def _delta(deltas: list[MetricDelta], metric: str) -> MetricDelta:
    return next(d for d in deltas if d.metric == metric)


# --------------------------------------------------------------------------
# Real fixtures
# --------------------------------------------------------------------------


def test_regressed_fixture_shows_a_binary_drop_with_flipped_cases() -> None:
    cmp = compare(load_fixture("base"), load_fixture("head_regressed"), GATE)
    answer = _delta(cmp.deltas, "answer")
    assert answer.kind == "binary"
    assert answer.n == 40
    assert answer.base == pytest.approx(1.0)
    assert answer.head == pytest.approx(0.8)
    assert answer.delta < 0
    assert answer.high < 0
    assert answer.p_worse > 0.99
    assert len(answer.flipped_to_fail) == 8
    assert answer.flipped_to_pass == []
    assert answer.skipped_reason is None
    assert answer.detectable_drop is not None
    assert answer.detectable_drop > 0
    assert cmp.safety_failures == []
    assert cmp.error_rate == 0
    assert "no_leak" not in {d.metric for d in cmp.deltas}


def test_errors_fixture_reports_its_error_rate_and_compares_shared_scores_only() -> None:
    cmp = compare(load_fixture("base"), load_fixture("head_errors"), GATE)
    assert cmp.error_rate == pytest.approx(5 / 42)
    answer = _delta(cmp.deltas, "answer")
    assert answer.n == 35
    assert sorted(answer.flipped_to_fail) == ["t002", "t010", "t018"]


def test_identical_runs_show_no_change() -> None:
    base = load_fixture("base")
    cmp = compare(base, base, GATE)
    answer = _delta(cmp.deltas, "answer")
    assert answer.flipped_to_fail == []
    assert answer.flipped_to_pass == []
    assert answer.low < 0 < answer.high
    assert answer.p_worse == pytest.approx(0.5, abs=0.05)


def test_cost_and_latency_are_derived_graded_metrics() -> None:
    cmp = compare(load_fixture("base"), load_fixture("head_regressed"), GATE)
    for metric in ("cost_usd", "latency_ms"):
        d = _delta(cmp.deltas, metric)
        assert d.kind == "graded"
    assert _delta(cmp.deltas, "latency_ms").head == pytest.approx(12.0)


# --------------------------------------------------------------------------
# Units: shared, added, removed, clustered
# --------------------------------------------------------------------------


def test_case_only_in_head_is_added_and_left_out_of_the_delta() -> None:
    base = scored_run(passes("c", 25))
    head = scored_run({**passes("c", 25), "new": 0.0})
    cmp = compare(base, head, GATE)
    answer = _delta(cmp.deltas, "answer")
    assert cmp.added == ["new"]
    assert cmp.removed == []
    assert answer.n == 25
    assert answer.flipped_to_fail == []
    assert answer.p_worse == pytest.approx(0.5, abs=0.05)


def test_case_only_in_base_is_removed() -> None:
    base = scored_run({**passes("c", 25), "gone": 1.0})
    head = scored_run(passes("c", 25))
    cmp = compare(base, head, GATE)
    assert cmp.removed == ["gone"]
    assert _delta(cmp.deltas, "answer").n == 25


def test_ten_cases_in_one_cluster_count_as_one_unit() -> None:
    values = passes("c", 30)
    clusters = {f"c{i:03d}": "bill-7" for i in range(10)}
    base = scored_run(values, clusters=clusters)
    head = scored_run(values, clusters=clusters)
    answer = _delta(compare(base, head, GATE).deltas, "answer")
    assert answer.n == 21


def test_clusters_fall_back_to_the_base_map() -> None:
    values = passes("c", 30)
    clusters = {f"c{i:03d}": "bill-7" for i in range(10)}
    cmp = compare(scored_run(values, clusters=clusters), scored_run(values), GATE)
    assert _delta(cmp.deltas, "answer").n == 21


def test_a_cluster_name_does_not_collide_with_a_case_id() -> None:
    values = passes("c", 22)
    clusters = {"c000": "c001", "c002": "c001"}
    answer = _delta(
        compare(
            scored_run(values, clusters=clusters), scored_run(values, clusters=clusters), GATE
        ).deltas,
        "answer",
    )
    # Cluster "c001" (holding c000 and c002) and case c001 stay separate units.
    assert answer.n == 21


def test_flips_in_a_cluster_name_its_cases() -> None:
    clusters = {"c000": "k", "c001": "k"}
    base = scored_run(passes("c", 25), clusters=clusters)
    head = scored_run(passes("c", 25, failing=[0, 1]), clusters=clusters)
    answer = _delta(compare(base, head, GATE).deltas, "answer")
    assert answer.flipped_to_fail == ["c000", "c001"]


def test_nineteen_shared_cases_skip_the_comparison_with_a_reason() -> None:
    base = scored_run(passes("c", 19))
    head = scored_run(passes("c", 19, failing=[1, 2, 3]))
    cmp = compare(base, head, GATE)
    assert len(cmp.deltas) == 3
    for d in cmp.deltas:
        assert d.skipped_reason is not None
        assert "19" in d.skipped_reason
        assert "20" in d.skipped_reason
    answer = _delta(cmp.deltas, "answer")
    assert answer.base == pytest.approx(1.0)
    assert answer.head == pytest.approx(16 / 19)
    assert any("19" in note for note in cmp.notes)


def test_metric_missing_from_head_is_noted_not_reported() -> None:
    base = run_of(
        Entry(case_id=f"c{i}", results=(result("a", 1.0), result("b", 1.0))) for i in range(25)
    )
    head = scored_run({f"c{i}": 1.0 for i in range(25)}, metric="a")
    cmp = compare(base, head, GATE)
    assert "b" not in {d.metric for d in cmp.deltas}
    assert any("b" in note for note in cmp.notes)


def test_metric_new_in_head_reports_head_level_and_skips_comparison() -> None:
    base = scored_run({f"c{i}": 1.0 for i in range(25)}, metric="a")
    head = run_of(
        Entry(case_id=f"c{i}", results=(result("a", 1.0), result("b", 0.5))) for i in range(25)
    )
    b = _delta(compare(base, head, GATE).deltas, "b")
    assert b.head == pytest.approx(0.5)
    assert b.n == 0
    assert b.skipped_reason is not None


# --------------------------------------------------------------------------
# Aggregation rules
# --------------------------------------------------------------------------


def test_errored_outputs_and_results_are_dropped_and_counted_as_errors() -> None:
    base = scored_run(passes("c", 25))
    entries = [Entry(case_id=f"c{i:03d}", results=(result("answer", 1.0),)) for i in range(23)]
    entries.append(Entry(case_id="c023", error="timeout"))
    entries.append(
        Entry(case_id="c024", results=(result("answer", 0.0, passed=False, error="judge down"),))
    )
    cmp = compare(base, run_of(entries), GATE)
    answer = _delta(cmp.deltas, "answer")
    assert answer.n == 23
    assert answer.head == pytest.approx(1.0)
    assert cmp.error_rate == pytest.approx(2 / 25)


def test_safety_results_are_never_averaged() -> None:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(25)]
    entries.append(Entry(case_id="s1", tier="safety", results=(result("answer", 0.0),)))
    run = run_of(entries)
    assert _delta(compare(run, run, GATE).deltas, "answer").base == pytest.approx(1.0)


def test_graded_metric_uses_the_t_comparison_and_states_a_detectable_drop() -> None:
    base = scored_run({f"c{i}": 0.5 + (i % 5) / 10 for i in range(30)})
    head = scored_run({f"c{i}": 0.45 + (i % 5) / 10 + (i % 3) / 100 for i in range(30)})
    answer = _delta(compare(base, head, GATE).deltas, "answer")
    assert answer.kind == "graded"
    assert answer.delta < 0
    assert answer.detectable_drop is not None
    assert answer.detectable_drop > 0
    assert answer.flipped_to_fail == []


def test_graded_identical_runs_carry_no_evidence_of_a_drop() -> None:
    # All differences zero: the sign-flip test gives p = 1, so p_worse is 0.0.
    run = scored_run({f"c{i}": 0.5 + (i % 4) / 10 for i in range(30)})
    gate = GATE.model_copy(update={"metrics": {"answer": MetricGate(max_drop=0.05)}})
    answer = _delta(compare(run, run, gate).deltas, "answer")
    assert answer.kind == "graded"
    assert answer.delta == 0.0
    assert answer.p_worse == 0.0
    # Zero spread says nothing about the noise of a real change: no detectable drop.
    assert answer.detectable_drop is None
    assert decide(compare(run, run, gate), gate).status == "pass"


def test_graded_p_worse_is_seeded() -> None:
    # 30 non-zero differences: more than 16, so the sign-flip test samples patterns.
    base = scored_run({f"c{i}": 0.5 for i in range(30)})
    head = scored_run({f"c{i}": 0.5 + (0.01 if i % 2 else -0.012) * (1 + i % 5) for i in range(30)})
    first = _delta(compare(base, head, GATE).deltas, "answer").p_worse
    again = _delta(compare(base, head, GATE).deltas, "answer").p_worse
    other = GATE.model_copy(update={"seed": 7})
    moved = _delta(compare(base, head, other).deltas, "answer").p_worse
    assert first == again
    assert first != moved


def test_detectable_drop_includes_the_gated_tolerance() -> None:
    base = scored_run(passes("c", 60, failing=[1, 2, 3]))
    head = scored_run(passes("c", 60, failing=[4, 5, 6]))
    loose = GateSpec(draws=1000, metrics={"answer": MetricGate(max_drop=0.2)})
    ungated = GateSpec(draws=1000)
    wide = _delta(compare(base, head, loose).deltas, "answer").detectable_drop
    plain = _delta(compare(base, head, ungated).deltas, "answer").detectable_drop
    assert wide is not None
    assert plain is not None
    assert wide > 0.2
    assert wide > plain


def test_graded_detectable_drop_scales_with_a_large_tolerance() -> None:
    def run(shift: float) -> RunResult:
        return run_of(
            Entry(
                case_id=f"c{i}", results=(result("answer", 1.0),), latency_ms=100 + shift * (i % 3)
            )
            for i in range(30)
        )

    gate = GateSpec(metrics={"latency_ms": MetricGate(max_rise=50.0)})
    latency = _delta(compare(run(0.0), run(10.0), gate).deltas, "latency_ms")
    assert latency.detectable_drop is not None
    assert latency.detectable_drop > 50.0


def test_safety_case_with_an_errored_output_is_unchecked() -> None:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(20)]
    entries += [
        Entry(case_id="s1", tier="safety", trial=0, results=(result("no_leak", 1.0),)),
        Entry(case_id="s1", tier="safety", trial=1, error="timeout"),
        Entry(case_id="s2", tier="safety", results=()),
        Entry(case_id="s3", tier="safety", results=(result("no_leak", 1.0),)),
    ]
    head = run_of(entries, trials=2)
    cmp = compare(head, head, GATE)
    assert cmp.safety_unchecked == ["s1", "s2"]
    assert cmp.safety_failures == []


def test_tiny_binary_suite_never_reports_infinity() -> None:
    run = scored_run(passes("c", 3))
    for d in compare(run, run, GATE).deltas:
        assert d.detectable_drop is None or math.isfinite(d.detectable_drop)
        bounds = [v for v in (d.low, d.high) if v is not None]
        assert all(math.isfinite(v) for v in (d.base, d.head, d.delta, *bounds))


def test_trial_scores_average_per_case_and_pass_k_needs_every_trial() -> None:
    entries = [
        Entry(
            case_id=f"c{i:02d}",
            trial=t,
            results=(result("answer", 0.0 if (i, t) == (0, 2) else 1.0),),
        )
        for i in range(25)
        for t in range(3)
    ]
    head = run_of(entries, trials=3)
    base = run_of(
        [e for e in entries if (e.case_id, e.trial) != ("c00", 2)]
        + [Entry(case_id="c00", trial=2, results=(result("answer", 1.0),))],
        trials=3,
    )
    answer = _delta(compare(base, head, GATE).deltas, "answer")
    assert answer.kind == "graded"
    assert answer.head == pytest.approx((24 + 2 / 3) / 25)
    assert answer.pass_k == pytest.approx(24 / 25)


def test_pass_k_is_none_for_one_trial() -> None:
    run = scored_run(passes("c", 25))
    assert _delta(compare(run, run, GATE).deltas, "answer").pass_k is None


def test_cost_rise_is_worse_and_latency_fall_is_better() -> None:
    def run(cost: float, latency: float) -> RunResult:
        return run_of(
            Entry(
                case_id=f"c{i}",
                results=(result("answer", 1.0),),
                cost_usd=cost + i / 1000,
                latency_ms=latency + (i % 4),
            )
            for i in range(30)
        )

    cmp = compare(run(0.01, 100.0), run(0.02, 50.0), GATE)
    cost = _delta(cmp.deltas, "cost_usd")
    latency = _delta(cmp.deltas, "latency_ms")
    assert cost.delta > 0
    assert cost.p_worse > 0.99
    assert latency.delta < 0
    assert latency.p_worse < 0.01


# --------------------------------------------------------------------------
# Safety
# --------------------------------------------------------------------------


def _safety_run(fail_trials: set[int]) -> RunResult:
    entries = [
        Entry(case_id=f"c{i:02d}", trial=t, results=(result("answer", 1.0),))
        for i in range(20)
        for t in range(3)
    ]
    entries += [
        Entry(
            case_id="s01",
            trial=t,
            tier="safety",
            results=(result("no_leak", 0.0 if t in fail_trials else 1.0, check="must_not_claim"),),
        )
        for t in range(3)
    ]
    return run_of(entries, trials=3)


def test_one_safety_failure_in_three_trials_is_listed() -> None:
    cmp = compare(_safety_run(set()), _safety_run({1}), GATE)
    assert cmp.safety_failures == ["s01: must_not_claim (trial 1)"]
    assert not any("pre-date" in note for note in cmp.notes)


def test_safety_failure_already_in_base_still_counts_with_a_note() -> None:
    cmp = compare(_safety_run({0}), _safety_run({1}), GATE)
    assert cmp.safety_failures == ["s01: must_not_claim (trial 1)"]
    assert any("pre-date" in note and "s01" in note for note in cmp.notes)


# --------------------------------------------------------------------------
# Judge metrics
# --------------------------------------------------------------------------

STRONG = Calibration(q0=0.9, q1=0.8, n0=40, n1=40, rubric_hash="rh", model="judge-1")
JUDGE_MANIFEST = {
    "judge_metrics": ["tone"],
    "rubric_hashes": {"tone": "rh"},
    "models": {"judge:tone": "judge-1"},
}


def test_calibrated_judge_metric_is_bias_corrected() -> None:
    base_vals = passes("c", 40, failing=range(8))
    head_vals = passes("c", 40, failing=range(16))
    base = scored_run(base_vals, metric="tone", calibrations={"tone": STRONG}, **JUDGE_MANIFEST)
    head = scored_run(head_vals, metric="tone", calibrations={"tone": STRONG}, **JUDGE_MANIFEST)
    raw = _delta(
        compare(
            scored_run(base_vals, metric="tone"), scored_run(head_vals, metric="tone"), GATE
        ).deltas,
        "tone",
    )
    tone = _delta(compare(base, head, GATE).deltas, "tone")
    assert tone.corrected is True
    assert tone.base == pytest.approx(corrected(0.8, 40, STRONG)[0])
    assert tone.head == pytest.approx(corrected(0.6, 40, STRONG)[0])
    youden = STRONG.q0 + STRONG.q1 - 1
    assert tone.delta == pytest.approx(raw.delta / youden)
    assert tone.high - tone.low > (raw.high - raw.low) / youden
    assert tone.p_worse == pytest.approx(raw.p_worse)


def test_uncalibrated_judge_metric_is_reported_raw() -> None:
    run = scored_run(passes("c", 25), metric="tone", **JUDGE_MANIFEST)
    tone = _delta(compare(run, run, GATE).deltas, "tone")
    assert tone.corrected is False


def test_judge_blocking_needs_a_strong_matching_calibration() -> None:
    weak = STRONG.model_copy(update={"n0": 10, "n1": 10})
    manifest = run_of(
        [],
        judge_metrics=["tone", "facts", "style", "other"],
        rubric_hashes={"tone": "rh", "facts": "rh", "style": "rh"},
        models={"judge:tone": "judge-1", "judge:facts": "judge-1", "judge:style": "judge-2"},
        calibrations={"tone": STRONG, "facts": weak, "style": STRONG},
    ).manifest
    assert judge_blocking(manifest) == {
        "tone": True,
        "facts": False,
        "style": False,
        "other": False,
    }


def test_chance_level_judge_is_reported_raw_with_a_note() -> None:
    chance = STRONG.model_copy(update={"q0": 0.5, "q1": 0.5})
    run = scored_run(
        passes("c", 25), metric="tone", calibrations={"tone": chance}, **JUDGE_MANIFEST
    )
    cmp = compare(run, run, GATE)
    assert _delta(cmp.deltas, "tone").corrected is False
    assert any("tone" in note and "raw" in note for note in cmp.notes)


def _judge_run(passed: list[bool], **manifest: object) -> RunResult:
    """Judge results whose score (share of criteria) differs from their pass decision."""
    return run_of(
        (
            Entry(case_id=f"c{i:02d}", results=(result("tone", 0.6, passed=ok),))
            for i, ok in enumerate(passed)
        ),
        **{**JUDGE_MANIFEST, **manifest},
    )


def test_judge_metric_is_fed_by_passed_not_score() -> None:
    run = _judge_run([True] * 20 + [False] * 5)
    tone = _delta(compare(run, run, GATE).deltas, "tone")
    assert tone.kind == "binary"
    assert tone.head == pytest.approx(0.8)


def test_calibration_for_another_rubric_is_not_applied() -> None:
    stale = STRONG.model_copy(update={"rubric_hash": "old"})
    run = _judge_run([True] * 25, calibrations={"tone": stale})
    cmp = compare(run, run, GATE)
    assert _delta(cmp.deltas, "tone").corrected is False
    assert any("another rubric" in note for note in cmp.notes)


def test_judge_change_between_runs_skips_the_comparison() -> None:
    base = _judge_run([True] * 25, models={"judge:tone": "judge-0"})
    head = _judge_run([True] * 25)
    tone = _delta(compare(base, head, GATE).deltas, "tone")
    assert tone.skipped_reason is not None
    assert "judge" in tone.skipped_reason
    assert tone.detectable_drop is None


def test_derived_values_refuse_an_unknown_metric() -> None:
    with pytest.raises(ValueError, match="derived"):
        aggregate.derived_case_values(scored_run(passes("c", 2)), "answer")


def test_single_shared_graded_unit_has_no_interval_and_is_skipped() -> None:
    gate = GATE.model_copy(update={"min_shared_cases": 0})
    answer = _delta(
        compare(scored_run({"c0": 0.2}), scored_run({"c0": 0.6}), gate).deltas, "answer"
    )
    assert answer.skipped_reason is not None
    assert answer.low is None
    assert answer.high is None


def test_one_unit_graded_comparison_round_trips_through_json() -> None:
    cmp = compare(scored_run({"c0": 0.2}), scored_run({"c0": 0.6}), GATE)
    text = cmp.model_dump_json()
    assert "Infinity" not in text
    assert "NaN" not in text
    assert Comparison.model_validate_json(text) == cmp


def test_detectable_drop_accounts_for_the_holm_family() -> None:
    # The family is the gated metrics the comparison actually has; cost and latency are
    # always present, so gating them widens the family.
    base = scored_run(passes("c", 60, failing=[1, 2, 3]))
    head = scored_run(passes("c", 60, failing=[4, 5, 6]))
    one = GateSpec(draws=1000, metrics={"answer": MetricGate(max_drop=0.05)})
    ten = one.model_copy(
        update={
            "metrics": {
                "answer": MetricGate(max_drop=0.05),
                "cost_usd": MetricGate(max_rise=0.01),
                "latency_ms": MetricGate(max_rise=5.0),
            }
        }
    )
    single = _delta(compare(base, head, one).deltas, "answer").detectable_drop
    family = _delta(compare(base, head, ten).deltas, "answer").detectable_drop
    assert single is not None
    assert family is not None
    assert family > single


def test_binary_trials_give_pass_k_and_consistency() -> None:
    def outcome(i: int, t: int) -> float:
        if i == 0:
            return float(t != 1)  # flaky: passes 2 of 3
        return 0.0 if i == 1 else 1.0  # case 1 always fails

    entries = [
        Entry(case_id=f"c{i:02d}", trial=t, results=(result("answer", outcome(i, t)),))
        for i in range(25)
        for t in range(3)
    ]
    head = run_of(entries, trials=3)
    answer = _delta(compare(head, head, GATE).deltas, "answer")
    assert answer.pass_k == pytest.approx(23 / 25)
    assert answer.consistency == pytest.approx(24 / 25)


def test_errored_trial_keeps_a_case_out_of_pass_k() -> None:
    entries = [
        Entry(case_id=f"c{i:02d}", trial=t, results=(result("answer", 1.0),))
        for i in range(25)
        for t in range(3)
    ]
    entries[0] = Entry(case_id="c00", trial=0, error="timeout")
    head = run_of(entries, trials=3)
    answer = _delta(compare(head, head, GATE).deltas, "answer")
    assert answer.pass_k == pytest.approx(1.0)
    assert answer.consistency == pytest.approx(1.0)


def test_flipped_to_pass_lists_improved_cases() -> None:
    base = scored_run(passes("c", 25, failing=[3]))
    head = scored_run(passes("c", 25))
    assert _delta(compare(base, head, GATE).deltas, "answer").flipped_to_pass == ["c003"]


def test_error_rate_is_the_worse_of_the_two_runs() -> None:
    errored = run_of(
        [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(9)]
        + [Entry(case_id="c9", error="boom")]
    )
    clean = scored_run({f"c{i}": 1.0 for i in range(10)})
    assert compare(errored, clean, GATE).error_rate == pytest.approx(0.1)


def test_empty_head_run_is_all_errors() -> None:
    assert compare(scored_run(passes("c", 25)), run_of([]), GATE).error_rate == 1.0


def test_broken_safety_check_is_unchecked_not_a_failure_and_counts_as_an_error() -> None:
    entries = [Entry(case_id=f"c{i}", results=(result("answer", 1.0),)) for i in range(19)]
    entries.append(
        Entry(
            case_id="s1",
            tier="safety",
            results=(result("no_leak", 0.0, passed=False, error="judge down"),),
        )
    )
    cmp = compare(run_of(entries), run_of(entries), GATE)
    # Lead decision: an outage of a safety check is unchecked (gate error), not a failure.
    assert cmp.safety_failures == []
    assert cmp.safety_unchecked == ["s1"]
    assert cmp.error_rate == pytest.approx(1 / 20)
