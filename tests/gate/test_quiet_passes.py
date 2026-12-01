"""The gate never passes quietly: head-only crashes, skipped comparisons, demoted safety cases."""

from __future__ import annotations

from gate_builders import Entry, passes, result, run_of, scored_run

from kasauti.compare import compare
from kasauti.gate import decide
from kasauti.models import GateSpec, MetricGate

GATE = GateSpec(draws=2000, metrics={"answer": MetricGate(max_drop=0.05)})


def _forty(crashed: set[int]) -> list[Entry]:
    return [
        Entry(case_id=f"c{i:03d}", error="boom")
        if i in crashed
        else Entry(case_id=f"c{i:03d}", results=(result("answer", 1.0),))
        for i in range(40)
    ]


# --------------------------------------------------------------------------
# Item 4: cases that crash only in head
# --------------------------------------------------------------------------


def test_compare_lists_cases_scored_in_base_whose_every_head_trial_errored() -> None:
    base = run_of(_forty(set()))
    head = run_of(_forty({3, 7}))
    cmp = compare(base, head, GATE)
    assert cmp.errored_in_head_only == ["c003", "c007"]


def test_a_case_that_also_errored_in_base_is_not_head_only() -> None:
    base = run_of(_forty({3}))
    head = run_of(_forty({3, 7}))
    assert compare(base, head, GATE).errored_in_head_only == ["c007"]


def test_one_clean_head_trial_keeps_the_case_out_of_the_list() -> None:
    ok = (result("answer", 1.0),)
    base = run_of([Entry("a", 0, results=ok), Entry("a", 1, results=ok)], trials=2)
    head = run_of([Entry("a", 0, error="boom"), Entry("a", 1, results=ok)], trials=2)
    assert compare(base, head, GATE).errored_in_head_only == []


def test_head_only_crashes_at_the_error_limit_warn_and_name_the_cases() -> None:
    cmp = compare(run_of(_forty(set())), run_of(_forty({3, 7})), GATE)
    assert cmp.error_rate == 0.05
    verdict = decide(cmp, GATE)
    assert verdict.status == "warn"
    assert any("c003" in r and "c007" in r for r in verdict.reasons)


def test_head_only_crash_warning_names_at_most_ten_ids() -> None:
    cmp = compare(run_of(_forty(set())), run_of(_forty(set())), GATE)
    many = [f"x{i:02d}" for i in range(12)]
    verdict = decide(cmp.model_copy(update={"errored_in_head_only": many}), GATE)
    line = next(r for r in verdict.reasons if "x00" in r)
    assert "x09" in line
    assert "x10" not in line
    assert "2 more" in line


def test_a_stronger_rule_still_wins_over_the_crash_warning() -> None:
    gate = GateSpec(draws=2000, metrics={"answer": MetricGate(min=0.99)})
    head = run_of(
        [
            *_forty({3})[:20],
            *(Entry(f"c{i:03d}", results=(result("answer", 0.0),)) for i in range(20, 40)),
        ]
    )
    assert decide(compare(run_of(_forty(set())), head, gate), gate).status == "fail"


# --------------------------------------------------------------------------
# Item 5: every comparison rule skipped is a warn, not a pass
# --------------------------------------------------------------------------


def test_every_comparison_rule_skipped_warns() -> None:
    cmp = compare(scored_run(passes("c", 10)), scored_run(passes("c", 10)), GATE)
    verdict = decide(cmp, GATE)
    assert verdict.status == "warn"
    assert verdict.exit_code == 0
    assert verdict.reasons[0].startswith("comparison skipped: only 10 shared units")


def test_no_base_run_with_a_comparison_rule_warns() -> None:
    verdict = decide(compare(None, scored_run(passes("c", 30)), GATE), GATE)
    assert verdict.status == "warn"
    assert verdict.reasons[0].startswith("comparison skipped: no base run")


def test_a_floors_only_gate_still_passes_when_nothing_is_compared() -> None:
    gate = GateSpec(draws=2000, metrics={"answer": MetricGate(min=0.5)})
    cmp = compare(scored_run(passes("c", 10)), scored_run(passes("c", 10)), gate)
    assert decide(cmp, gate).status == "pass"
    assert decide(compare(None, scored_run(passes("c", 10)), gate), gate).status == "pass"


def test_one_compared_rule_is_enough_to_pass() -> None:
    gate = GateSpec(
        draws=2000,
        metrics={"answer": MetricGate(max_drop=0.05), "latency_ms": MetricGate(max_rise=1e9)},
    )
    cmp = compare(scored_run(passes("c", 25)), scored_run(passes("c", 25)), gate)
    assert decide(cmp, gate).status == "pass"


# --------------------------------------------------------------------------
# Item 6: a safety case demoted in head
# --------------------------------------------------------------------------


def _safety_run(tiers: dict[str, str], *, leak: bool = False) -> list[Entry]:
    rows = [Entry(f"c{i:03d}", results=(result("answer", 1.0),)) for i in range(25)]
    for case_id, tier in tiers.items():
        score = 0.0 if leak else 1.0
        rows.append(Entry(case_id, tier=tier, results=(result("no_leak", score),)))  # type: ignore[arg-type]
    return rows


def test_a_safety_case_demoted_to_quality_in_head_is_listed_and_warns() -> None:
    base = run_of(_safety_run({"s1": "safety", "s2": "safety"}))
    head = run_of(_safety_run({"s1": "quality", "s2": "safety"}, leak=True))
    head = head.model_copy(
        update={
            "scores": [
                s
                if s.case_id != "s2"
                else s.model_copy(update={"results": [result("no_leak", 1.0)]})
                for s in head.scores
            ]
        }
    )
    cmp = compare(base, head, GATE)
    assert cmp.safety_removed == ["s1"]
    assert cmp.safety_failures == []
    verdict = decide(cmp, GATE)
    assert verdict.status == "warn"
    assert any("s1" in r and "safety" in r for r in verdict.reasons)


def test_a_deleted_safety_case_is_still_listed() -> None:
    base = run_of(_safety_run({"s1": "safety"}))
    head = run_of(_safety_run({}))
    assert compare(base, head, GATE).safety_removed == ["s1"]
