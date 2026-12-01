"""Audit fixes from the statistics review: shared aggregation, honest negative checks, mutants."""

from __future__ import annotations

from audit_helpers import EmptyIsSuccess, make_check

from kasauti import aggregate
from kasauti.audit.report import render_audit, render_audit_text
from kasauti.audit.runner import audit, metric_levels
from kasauti.models import Case, CaseOutput, CaseScore, CheckResult, GateSpec, MetricGate
from kasauti.protocols import Check


def _negative_checks() -> list[Check]:
    return [
        make_check(check="must_not_claim", field="notes", patterns=["guarantee"], metric="claim_a"),
        make_check(check="must_not_claim", field="memo", patterns=["refund"], metric="claim_b"),
    ]


def test_metric_levels_follow_the_shared_aggregation() -> None:
    cases = [Case(id="a", input={}, cluster="k"), Case(id="b", input={}, cluster="k")]
    cases.append(Case(id="k", input={}))
    scores = [
        CaseScore(
            case_id=cid,
            trial=0,
            tier="quality",
            results=[CheckResult(check="judge", metric="tone", score=0.6, passed=cid != "b")],
        )
        for cid in ("a", "b", "k")
    ]
    clusters = {"a": "k", "b": "k"}
    assert metric_levels(cases, scores) == aggregate.quality_levels(scores, clusters)
    # A judge metric is fed by passed, not score: unit k = mean(1, 0), case k = 1.
    judged = metric_levels(cases, scores, judge_metrics={"tone"})
    assert judged == {"tone": 0.75}


async def test_negative_checks_that_pass_on_empty_output_do_not_break_an_honest_suite(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    checks = [make_check(check="equals", field="vendor", metric="vendor"), *_negative_checks()]
    report = await audit(invoice_cases, invoice_outputs, checks)
    assert not report.broken
    assert report.passes_on_empty == ["must_not_claim (claim_a)", "must_not_claim (claim_b)"]
    text = render_audit(report)
    assert "passes on empty output" in text.lower()
    assert r"must\_not\_claim (claim\_a)" in text  # markdown-escaped


async def test_a_suite_whose_every_check_passes_on_empty_output_is_still_broken(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    report = await audit(invoice_cases, invoice_outputs, [EmptyIsSuccess(), *_negative_checks()])
    assert report.broken


async def test_mutants_on_outputs_no_result_passed_are_left_out(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput]
) -> None:
    vendor = make_check(check="equals", field="vendor", metric="vendor")
    wrong = [
        o.model_copy(update={"output": {**o.output, "vendor": "nobody"}}) if i < 2 else o
        for i, o in enumerate(invoice_outputs)
    ]
    full = await audit(invoice_cases, invoice_outputs, [vendor])
    half = await audit(invoice_cases, wrong, [vendor])
    assert full.skipped_unkillable == 0
    assert half.skipped_unkillable > 0
    assert half.killed + len(half.survived) + half.skipped_unkillable == full.killed + len(
        full.survived
    )
    text = render_audit(half)
    assert f"{half.skipped_unkillable} mutant(s)" in text


async def test_report_says_which_kill_rate_to_read(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    report = await audit(invoice_cases, invoice_outputs, invoice_checks)
    text = render_audit(report)
    assert "mixes coverage with strength" in text
    assert "per check" in text.lower()


async def test_plain_text_render_has_no_markdown_or_html_escapes(
    invoice_cases: list[Case], invoice_outputs: list[CaseOutput], invoice_checks: list[Check]
) -> None:
    gate = GateSpec(metrics={"total": MetricGate(min=0.9)})
    cases = [c.model_copy(update={"id": f"a_b<{c.id}>"}) for c in invoice_cases]
    outputs = [o.model_copy(update={"case_id": f"a_b<{o.case_id}>"}) for o in invoice_outputs]
    report = await audit(cases, outputs, invoice_checks, gate=gate)
    text = render_audit_text(report)
    for token in ("&gt;", "&lt;", "\\_", "**", "| --- |", "## "):
        assert token not in text
    assert "a_b<inv0>" in text
    assert "SUITE: SOUND" in text
    assert "any one check caught it" in text
    assert "any one check caught it" in render_audit(report)
