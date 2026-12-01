"""Skipped comparisons: each skipped metric listed once, and no flip lists for them."""

from __future__ import annotations

from kasauti.aggregate import skip_notes
from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.markdown import render_markdown
from kasauti.report.skips import FLIPS_NOT_LISTED, dedupe_notes, skip_pairs

SKIP = "only 12 shared units; the rule needs at least 20"
OTHER = "no base run: the comparison: needs both sides"
PASS = Verdict(status="pass", reasons=["no metric is gated"], exit_code=0)


def _delta(metric: str = "answer", **update: object) -> MetricDelta:
    fields: dict[str, object] = {
        "metric": metric,
        "kind": "binary",
        "base": 1.0,
        "head": 0.5,
        "delta": -0.5,
        "low": -0.6,
        "high": -0.2,
        "p_worse": 0.99,
        "n": 12,
    }
    fields.update(update)
    return MetricDelta.model_validate(fields)


def _notes_section(body: str) -> str:
    return body.split("### Notes", 1)[1] if "### Notes" in body else ""


def test_compare_note_and_delta_skip_render_once_per_metric(pass_story) -> None:
    deltas = [_delta(skipped_reason=SKIP), _delta("tone", skipped_reason=SKIP)]
    cmp = Comparison(deltas=deltas, notes=skip_notes(deltas))
    body = render_markdown(cmp, PASS, pass_story.manifests)
    notes = _notes_section(body)
    assert notes.count("answer") == 1
    assert notes.count("tone") == 1
    assert notes.count("only 12 shared units") == 1


def test_gate_reason_covers_the_compare_note(pass_story) -> None:
    deltas = [_delta(skipped_reason=SKIP)]
    cmp = Comparison(deltas=deltas, notes=skip_notes(deltas))
    reason = f"answer: comparison rule skipped: {SKIP}"
    verdict = Verdict(status="pass", reasons=[reason], exit_code=0)
    body = render_markdown(cmp, verdict, pass_story.manifests)
    assert "### Notes" not in body
    assert body.count("only 12 shared units") == 2  # headline and the reason


def test_partly_covered_compare_note_keeps_only_the_new_metric() -> None:
    deltas = [_delta(skipped_reason=SKIP), _delta("tone", skipped_reason=SKIP)]
    cmp = Comparison(deltas=deltas, notes=skip_notes(deltas))
    reasons = [f"answer: comparison rule skipped: {SKIP}"]
    notes = dedupe_notes(cmp, reasons)
    assert notes == [f"tone: comparison rule skipped: {SKIP}"]


def test_different_reasons_for_the_same_metric_both_stay() -> None:
    cmp = Comparison(
        deltas=[_delta(skipped_reason=SKIP)],
        notes=[f"comparison rule skipped for answer: {OTHER}"],
    )
    notes = dedupe_notes(cmp, [])
    assert len(notes) == 2


def test_reason_containing_a_colon_is_parsed_whole() -> None:
    deltas = [_delta(skipped_reason=OTHER)]
    assert skip_pairs(skip_notes(deltas)[0], deltas) == {("answer", OTHER)}
    gate_line = f"answer: comparison rule skipped: {OTHER}"
    assert skip_pairs(gate_line, deltas) == {("answer", OTHER)}
    assert skip_pairs("5 head outputs errored", deltas) == set()


def test_plain_notes_keep_their_old_dedupe() -> None:
    cmp = Comparison(deltas=[_delta()], notes=["a note", "a note", "said already"])
    assert dedupe_notes(cmp, ["it was said already here"]) == ["a note"]


def test_skipped_metric_has_no_flip_lists(pass_story) -> None:
    skipped = _delta(skipped_reason=SKIP, flipped_to_fail=["t001"], flipped_to_pass=["t002"])
    live = _delta("tone", flipped_to_fail=["t003"])
    cmp = Comparison(deltas=[skipped, live])
    body = render_markdown(cmp, PASS, pass_story.manifests)
    assert "answer: flipped" not in body
    assert "- t001" not in body
    assert "- t002" not in body
    assert "tone: flipped to fail" in body
    assert body.count(FLIPS_NOT_LISTED) == 1
    assert body.index(FLIPS_NOT_LISTED) > body.index("### Metrics")


def test_no_flip_note_without_a_skipped_metric(pass_story) -> None:
    cmp = Comparison(deltas=[_delta(flipped_to_fail=["t003"])])
    assert FLIPS_NOT_LISTED not in render_markdown(cmp, PASS, pass_story.manifests)
