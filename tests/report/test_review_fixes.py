"""Fixes from the spec review that drove the real CLI (report wording and layout)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from kasauti.github import upsert_comment
from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.escape import PROSE_MAX, escape_prose, plain_prose
from kasauti.report.markdown import render_markdown
from kasauti.report.text import render_text

# A real fail reason as kasauti.gate writes it (over 160 characters).
FAIL_REASON = (
    "answer: the estimated drop -0.1868 (interval -0.3251 to -0.07753, 40 units) is beyond"
    " max_drop 0.05, and the evidence that head is worse is strong: P(head is worse at all)"
    " 0.999 survives the Holm step-down at alpha 0.03 over 1 gated metric(s)"
)
SKIP = "only 12 shared units; the rule needs at least 20"


def _delta(**update: object) -> MetricDelta:
    fields: dict[str, object] = {
        "metric": "answer",
        "kind": "binary",
        "base": 1.0,
        "head": 0.5,
        "delta": -0.433,
        "low": -0.6,
        "high": -0.2,
        "p_worse": 0.997,
        "n": 12,
        "detectable_drop": 0.3,
    }
    fields.update(update)
    return MetricDelta.model_validate(fields)


def _md(story, cmp: Comparison, verdict: Verdict) -> str:
    return render_markdown(cmp, verdict, story.manifests)


def _row(body: str, metric: str) -> str:
    return next(line for line in body.splitlines() if line.startswith(f"| {metric}"))


def _header(body: str) -> str:
    return next(line for line in body.splitlines() if line.startswith("| Metric |"))


# 1. Reasons keep their evidence.
def test_long_fail_reason_keeps_the_probability_in_markdown_and_text(pass_story) -> None:
    verdict = Verdict(status="fail", reasons=[FAIL_REASON], exit_code=1)
    cmp = Comparison(deltas=[_delta(n=40)])
    assert "0.999 survives the Holm step-down" in _md(pass_story, cmp, verdict)
    assert "P(head is worse at all) 0.999 survives" in render_text(cmp, verdict)


def test_prose_over_its_cap_is_cut_at_a_clause_with_a_marker() -> None:
    text = "; ".join(f"clause number {i} says something" for i in range(100))
    out = plain_prose(text)
    assert len(out) <= PROSE_MAX
    assert PROSE_MAX >= 600
    assert out.endswith("says something (truncated)")
    assert "\N{HORIZONTAL ELLIPSIS}" not in out
    assert escape_prose(text).endswith("(truncated)")


def test_short_prose_is_untouched() -> None:
    assert plain_prose("a: b, c") == "a: b, c"


def test_prose_without_any_boundary_still_fits() -> None:
    out = plain_prose("x" * 5000)
    assert len(out) <= PROSE_MAX
    assert out.endswith("(truncated)")


def test_notes_are_not_cut_at_160(pass_story) -> None:
    note = "n" * 150 + ", and the important tail of this note survives"
    cmp = Comparison(deltas=[_delta(n=40)], notes=[note])
    body = _md(pass_story, cmp, Verdict(status="pass", reasons=[], exit_code=0))
    assert "important tail of this note survives" in body


def test_ids_keep_the_short_cap(pass_story) -> None:
    long_id = "c" * 400
    cmp = Comparison(deltas=[_delta(n=40)], added=[long_id])
    body = _md(pass_story, cmp, Verdict(status="pass", reasons=[], exit_code=0))
    assert long_id not in body
    assert "c" * 159 + "\N{HORIZONTAL ELLIPSIS}" in body


# 2. A skipped comparison is visible in the headline and does not look like a regression.
def _skipped_story(pass_story) -> tuple[Comparison, Verdict]:
    cmp = Comparison(
        deltas=[_delta(skipped_reason=SKIP)], notes=[f"answer: comparison rule skipped: {SKIP}"]
    )
    reasons = [
        "every gated metric is within its limits",
        f"answer: comparison rule skipped: {SKIP}",
    ]
    return cmp, Verdict(status="pass", reasons=reasons, exit_code=0)


def test_headline_says_the_comparison_was_skipped(pass_story) -> None:
    cmp, verdict = _skipped_story(pass_story)
    body = _md(pass_story, cmp, verdict)
    headline = body.splitlines()[1]
    assert headline.startswith("## Kasauti PASS, comparison skipped: answer: only 12 shared")
    assert "no blocking change found" not in headline
    first = render_text(cmp, verdict).splitlines()[0]
    assert first.startswith("Kasauti PASS, comparison skipped: answer: only 12 shared units")


def test_fail_headline_adds_the_skip(pass_story) -> None:
    cmp, verdict = _skipped_story(pass_story)
    second = cmp.deltas[0].model_copy(update={"metric": "tone"})
    cmp = cmp.model_copy(update={"deltas": [*cmp.deltas, second]})
    reasons = ["answer: head 0.5 is under min 0.9 (base 1)", *verdict.reasons[1:]]
    reasons.append(f"tone: comparison rule skipped: {SKIP}")
    fail = Verdict(status="fail", reasons=reasons, exit_code=1)
    headline = _md(pass_story, cmp, fail).splitlines()[1]
    assert headline.startswith("## Kasauti FAIL: this change blocks the merge; comparison skipped")
    assert headline.endswith("(and 1 more)")


def test_ungated_skip_leaves_the_headline_alone(pass_story) -> None:
    cmp = Comparison(deltas=[_delta(metric="latency_ms", kind="graded", skipped_reason=SKIP)])
    verdict = Verdict(status="pass", reasons=["no metric is gated"], exit_code=0)
    assert "PASS: no blocking change found" in _md(pass_story, cmp, verdict).splitlines()[1]


def test_skipped_row_shows_not_available_instead_of_numbers(pass_story) -> None:
    cmp, verdict = _skipped_story(pass_story)
    row = _row(_md(pass_story, cmp, verdict), "answer")
    assert "| 1.000 | 0.500 | n/a | n/a | n/a | n/a | 12 |" in row
    assert "-0.433" not in row
    assert "99.7%" not in row
    tone = next(line for line in render_text(cmp, verdict).splitlines() if "answer (" in line)
    assert "change n/a" in tone
    assert "P(worse) n/a" in tone


def test_row_without_base_shows_not_available_for_base(pass_story) -> None:
    delta = _delta(base=0.0, n=0, skipped_reason="no base run")
    body = _md(
        pass_story, Comparison(deltas=[delta]), Verdict(status="pass", reasons=[], exit_code=0)
    )
    assert "| n/a | 0.500 | n/a | n/a | n/a | n/a | 0 |" in _row(body, "answer")


# 3. An error report shows levels only.
def _error(pass_story) -> tuple[Comparison, Verdict]:
    delta = _delta(n=35, flipped_to_fail=["t002", "t010"])
    cmp = Comparison(deltas=[delta], error_rate=0.5, safety_unchecked=["s001", "s002"])
    reason = "error_rate: 50.0% of outputs hit a target or judge error, above max_error_rate 5.0%"
    return cmp, Verdict(status="error", reasons=[reason], exit_code=2)


def test_error_report_shows_levels_only(pass_story) -> None:
    cmp, verdict = _error(pass_story)
    body = _md(pass_story, cmp, verdict)
    assert "could not be judged" in body
    assert "| answer | 1.000 | 0.500 |" in body
    for hidden in ("-0.433", "99.7%", "Interval", "P(worse)", "flipped", "- t002"):
        assert hidden not in body
    assert "- s001" in body
    assert "- s002" in body


def test_error_text_shows_levels_only(pass_story) -> None:
    cmp, verdict = _error(pass_story)
    text = render_text(cmp, verdict)
    assert "could not be judged" in text
    assert "answer: base 1.000, head 0.500" in text
    assert "P(worse)" not in text
    assert "-0.433" not in text
    assert "  - s001" in text


# 4. Each distinct line once across reasons and notes.
def test_skip_line_is_rendered_once(pass_story) -> None:
    cmp, verdict = _skipped_story(pass_story)
    cmp = cmp.model_copy(
        update={
            "deltas": [*cmp.deltas, _delta(metric="cost_usd", kind="graded", skipped_reason=SKIP)],
            "notes": [*cmp.notes, f"cost_usd: comparison rule skipped: {SKIP}"],
        }
    )
    body = _md(pass_story, cmp, verdict)
    assert body.count("answer: comparison rule skipped") == 1
    assert body.count("cost\\_usd: comparison rule skipped") == 1
    assert "comparison skipped: only" not in body.split("### Metrics")[1]


# 5. Zero and near-zero values.
def test_negligible_rate_change_prints_three_decimals(pass_story) -> None:
    delta = _delta(base=0.9, head=0.90000967, delta=0.00000967, low=-0.0001, high=0.0001, n=40)
    body = _md(
        pass_story, Comparison(deltas=[delta]), Verdict(status="pass", reasons=[], exit_code=0)
    )
    row = _row(body, "answer")
    assert "| 0.900 | 0.900 | 0.000 | [0.000, 0.000] |" in row
    assert "0.00000967" not in row


def test_zero_change_does_not_print_a_certain_p_worse(pass_story) -> None:
    cost = _delta(
        metric="cost_usd",
        kind="graded",
        base=0.0,
        head=0.0,
        delta=0.0,
        low=0.0,
        high=0.0,
        p_worse=1.0,
        n=42,
        detectable_drop=None,
    )
    body = _md(
        pass_story, Comparison(deltas=[cost]), Verdict(status="pass", reasons=[], exit_code=0)
    )
    assert "100.0%" not in _row(body, "cost\\_usd")


def test_costs_keep_significant_digits(pass_story) -> None:
    cost = _delta(
        metric="cost_usd",
        kind="graded",
        base=0.0001,
        head=0.00012,
        delta=0.00002,
        low=0.00001,
        high=0.00003,
        p_worse=0.9,
        n=40,
        detectable_drop=0.00005,
    )
    body = _md(
        pass_story, Comparison(deltas=[cost]), Verdict(status="pass", reasons=[], exit_code=0)
    )
    assert "+\\$0.0000200" in _row(body, "cost\\_usd")


def test_detectable_column_is_a_change_with_a_rise_footnote(pass_story) -> None:
    latency = _delta(
        metric="latency_ms",
        kind="graded",
        base=800.0,
        head=900.0,
        delta=100.0,
        low=-10.0,
        high=210.0,
        p_worse=0.9,
        n=40,
        detectable_drop=150.0,
    )
    body = _md(
        pass_story,
        Comparison(deltas=[_delta(n=40), latency]),
        Verdict(status="pass", reasons=[], exit_code=0),
    )
    assert "Detectable change" in _header(body)
    assert "Detectable drop" not in _header(body)
    note = next(line for line in body.splitlines() if line.startswith("Detectable change"))
    assert "smallest rise" in note
    text = render_text(
        Comparison(deltas=[latency]), Verdict(status="pass", reasons=[], exit_code=0)
    )
    assert "detectable rise 150.0 ms" in text


# 6. Legend.
def test_legend_explains_n_levels_and_change(fail_story) -> None:
    body = render_markdown(fail_story.cmp, fail_story.verdict, fail_story.manifests)
    legend = next(line for line in body.splitlines() if line.startswith("n counts"))
    assert "shared" in legend
    assert "head minus base" in legend.lower()
    assert "levels" in legend.lower()


# 7. Reliability columns.
def test_reliability_headers_say_what_they_are(pass_story) -> None:
    deltas = [_delta(n=40, pass_k=0.5), _delta(metric="other", n=40, consistency=0.75)]
    header = _header(
        _md(pass_story, Comparison(deltas=deltas), Verdict(status="pass", reasons=[], exit_code=0))
    )
    cells = [c.strip() for c in header.strip("|").split("|")]
    k = next(c for c in cells if c.startswith("pass^k"))
    c = next(c for c in cells if c.startswith("Consistency"))
    assert k != "pass^k"
    assert len(k.split()) <= 4
    assert c != "Consistency"
    assert len(c.split()) <= 4


# 8. The 403 fallback can be turned off.
async def test_forbidden_without_summary_fallback_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    transport = httpx.MockTransport(lambda request: httpx.Response(403, json={}))
    async with httpx.AsyncClient(transport=transport) as http:
        await upsert_comment(
            "acme/books", 7, "body", "<!-- m -->", "tok", http, summary_fallback=False
        )
    assert not summary.exists()


# 9. Footer.
def test_footer_shows_dirty_and_missing_repository(fail_story) -> None:
    base = fail_story.manifests["base"].model_copy(update={"git_sha": "unknown"})
    head = fail_story.manifests["head"].model_copy(update={"git_sha": "abcdef1234+dirty"})
    body = render_markdown(fail_story.cmp, fail_story.verdict, {"base": base, "head": head})
    footer = body.splitlines()[-1]
    assert "base no git repository" in footer
    assert "head abcdef1+dirty" in footer
    assert "unknown" not in footer
