"""Plan tests for the PR comment renderer (A7)."""

from __future__ import annotations

import os
from pathlib import Path

from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.markdown import GITHUB_BODY_LIMIT, marker_for, render_markdown

GOLDEN = Path(__file__).resolve().parent / "golden"


def _check_golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("KASAUTI_UPDATE_GOLDEN") == "1":
        path.write_text(text, encoding="utf-8", newline="\n")
    with path.open(encoding="utf-8", newline="") as handle:
        assert text == handle.read()


def _render(s, **kwargs: object) -> str:
    return render_markdown(s.cmp, s.verdict, s.manifests, **kwargs)  # type: ignore[arg-type]


# Plan test 1: golden-file comments for the three fixture runs.
def test_golden_comment_for_each_fixture_story(story) -> None:
    _check_golden(f"{story.name}.md", _render(story))


def test_comment_starts_with_hidden_marker(story) -> None:
    body = _render(story)
    assert body.startswith(marker_for("toy") + "\n")
    assert marker_for("toy").startswith("<!--")
    assert marker_for("toy").endswith("-->")


def test_marker_cannot_close_the_html_comment_early() -> None:
    marker = marker_for("evil --> <b>x</b>")
    assert marker.count("-->") == 1
    assert "<b>" not in marker


def test_headline_names_the_verdict(fail_story, error_story) -> None:
    assert "FAIL" in _render(fail_story).split("\n")[1]
    assert "ERROR" in _render(error_story)
    assert "exit code 2" in _render(error_story)


# Plan test 2: safety failures render above the metric table.
def test_safety_failures_render_above_metric_table(fail_story) -> None:
    s = fail_story
    cmp = s.cmp.model_copy(update={"safety_failures": ["s001: must_not_claim (trial 0)"]})
    body = render_markdown(cmp, s.verdict, s.manifests)
    safety_at = body.index("s001: must\\_not\\_claim (trial 0)")
    table_at = body.index("| Metric |")
    assert safety_at < table_at
    assert body.index("Safety failures") < table_at


# Plan test 3: each metric row shows change, interval, P(worse) and detectable drop.
def test_metric_row_shows_change_interval_p_worse_and_detectable_drop(fail_story) -> None:
    body = _render(fail_story)
    header = next(line for line in body.splitlines() if line.startswith("| Metric |"))
    for column in ("Base", "Head", "Change", "Interval", "P(worse)", "Detectable change"):
        assert column in header
    row = next(line for line in body.splitlines() if line.startswith("| answer |"))
    assert "-0.200" in row
    assert "[-0.331, -0.094]" in row
    assert "100.0%" in row
    assert "0.075" in row


def _row_for(body: str, metric: str) -> str:
    return next(line for line in body.splitlines() if line.startswith(f"| {metric}"))


def _delta(**update: object) -> MetricDelta:
    fields: dict[str, object] = {
        "metric": "tone",
        "kind": "graded",
        "base": 0.7,
        "head": 0.6,
        "delta": -0.1,
        "low": -0.3,
        "high": 0.1,
        "p_worse": 0.8,
        "n": 30,
    }
    fields.update(update)
    return MetricDelta.model_validate(fields)


def _body(pass_story, *deltas: MetricDelta, verdict: Verdict | None = None) -> str:
    verdict = verdict or Verdict(status="pass", reasons=[], exit_code=0)
    return render_markdown(Comparison(deltas=list(deltas)), verdict, pass_story.manifests)


def test_no_detectable_drop_names_the_blind_spot(fail_story) -> None:
    row = _row_for(_render(fail_story), "latency")
    assert row.endswith("| none: suite too small | 40 |")


def test_skipped_comparison_shows_detectable_drop_as_not_available(pass_story) -> None:
    row = _row_for(_body(pass_story, _delta(skipped_reason="too few")), "tone")
    assert "none: suite too small" not in row
    assert "n/a" in row


def test_unbounded_interval_side_says_unbounded(pass_story) -> None:
    row = _row_for(_body(pass_story, _delta(low=None, high=None)), "tone")
    assert "[unbounded, unbounded]" in row


def test_tiny_costs_keep_their_digits_and_units(pass_story) -> None:
    cost = _delta(
        metric="cost_usd",
        base=0.0001,
        head=0.00012,
        delta=0.00002,
        low=0.00001,
        high=0.00003,
        detectable_drop=0.00005,
    )
    latency = _delta(
        metric="latency_ms", base=812.0, head=640.5, delta=-171.5, low=-200.0, high=-150.0
    )
    body = _body(pass_story, cost, latency)
    row = _row_for(body, "cost\\_usd")
    # The dollar sign is escaped, so GitHub cannot read two cells as inline math.
    assert "| \\$0.000100 | \\$0.000120 | +\\$0.0000200 |" in row
    assert "[\\$0.0000100, \\$0.0000300]" in row
    assert "\\$0.0000500" in row
    assert row.count("$") == row.count("\\$")
    assert "0.000 " not in row
    assert "| 812.0 ms | 640.5 ms | -171.5 ms |" in _row_for(body, "latency\\_ms")


def test_pass_k_and_consistency_columns_appear_when_present(pass_story) -> None:
    body = _body(pass_story, _delta(pass_k=0.5, consistency=0.75), _delta(metric="other"))
    header = next(line for line in body.splitlines() if line.startswith("| Metric |"))
    assert "pass^k" in header
    assert "Consistency" in header
    assert "| 50.0% | 75.0% |" in _row_for(body, "tone")
    assert _row_for(body, "other").endswith("| n/a | n/a |")


def test_columns_absent_without_pass_k_or_consistency(fail_story) -> None:
    body = _render(fail_story)
    assert "pass^k" not in body
    assert "Consistency" not in body


def test_graded_interval_is_marked_approximate_with_a_footnote(pass_story) -> None:
    body = _body(pass_story, _delta(), _delta(metric="answer", kind="binary"))
    assert "†" in _row_for(body, "tone")
    assert "†" not in _row_for(body, "answer")
    footnote = next(line for line in body.splitlines() if line.startswith("† "))
    assert "sign-flip" in footnote
    assert "t interval" in footnote


def test_no_footnote_when_every_metric_is_binary(pass_story) -> None:
    assert "†" not in _body(pass_story, _delta(metric="answer", kind="binary"))


def test_p_worse_is_explained_under_the_table(fail_story) -> None:
    lines = _render(fail_story).splitlines()
    note = next(line for line in lines if line.startswith("P(worse) is"))
    assert "not the probability" in note
    assert "max_drop" in note
    assert "p_threshold" in note
    assert lines.index(note) > max(i for i, line in enumerate(lines) if line.startswith("|"))


def test_reason_and_safety_flood_cannot_push_out_the_table(fail_story) -> None:
    flood = [f"reason-{i:05d} " + "&" * 150 for i in range(5000)]
    cmp = fail_story.cmp.model_copy(update={"safety_failures": flood})
    verdict = Verdict(status="fail", reasons=flood, exit_code=1)
    body = render_markdown(cmp, verdict, fail_story.manifests)
    assert len(body) < GITHUB_BODY_LIMIT
    assert "| answer | binary |" in body
    assert "| latency\\_ms | graded † |" in body
    assert "reason-00000" in body
    assert "cut to fit GitHub's size limit" in body


def test_marker_differs_for_suites_that_share_a_token() -> None:
    assert marker_for("a b") != marker_for("a_b")
    assert marker_for("a b") == marker_for("a b")
    assert "suite=a_b-" in marker_for("a b")


def test_flipped_cases_and_notes_are_listed(fail_story, error_story) -> None:
    body = _render(fail_story)
    for case_id in ("t011", "t024", "t039"):
        assert f"- {case_id}" in body
    assert "5 head outputs errored" in _render(error_story)


def test_added_removed_skipped_and_pass_k(pass_story) -> None:
    delta = MetricDelta(
        metric="tone",
        kind="graded",
        base=0.7,
        head=0.6,
        delta=-0.1,
        low=-0.3,
        high=0.1,
        p_worse=0.8,
        n=12,
        pass_k=0.5,
        corrected=True,
        skipped_reason="only 12 shared cases, fewer than 20",
    )
    cmp = Comparison(deltas=[delta], added=["new1"], removed=["old1"])
    verdict = Verdict(status="warn", reasons=["tone: weak evidence"], exit_code=0)
    body = render_markdown(cmp, verdict, pass_story.manifests)
    assert "pass^k" in body
    assert "Consistency" not in body
    assert "(corrected)" in body
    assert "only 12 shared cases" in body
    assert "- new1" in body
    assert "- old1" in body


def test_footer_shows_shortened_manifest(fail_story) -> None:
    body = _render(fail_story)
    footer = body.splitlines()[-1]
    assert "0000000" in footer
    assert "1111111" in footer
    assert "0" * 40 not in body
    assert "79ac288a817d" in footer
    assert "79ac288a817da0ab0568" not in body
    assert "0.1.0" in footer


def test_footer_lists_models(fail_story) -> None:
    s = fail_story
    head = s.manifests["head"].model_copy(update={"models": {"judge": "gpt-x-mini"}})
    body = render_markdown(s.cmp, s.verdict, {"base": s.manifests["base"], "head": head})
    assert "judge: gpt-x-mini" in body.splitlines()[-1]


# Plan test 4: body stays under GitHub's 65,536-character limit.
def test_huge_comparison_stays_under_limit_and_truncates_lists(fail_story) -> None:
    ids = [f"case-{i:05d}-" + "x" * 90 for i in range(5000)]
    deltas = [
        MetricDelta(
            metric=f"metric_{m:03d}_" + "y" * 60,
            kind="binary",
            base=0.9,
            head=0.8,
            delta=-0.1,
            low=-0.2,
            high=0.0,
            p_worse=0.9,
            n=5000,
            flipped_to_fail=ids,
        )
        for m in range(400)
    ]
    cmp = Comparison(deltas=deltas, added=ids, removed=ids, safety_failures=ids, notes=ids)
    verdict = Verdict(status="fail", reasons=ids, exit_code=1)
    details = {case_id: ["detail " * 30] * 5 for case_id in ids}
    body = render_markdown(cmp, verdict, fail_story.manifests, show_inputs=True, details=details)
    assert len(body) < GITHUB_BODY_LIMIT
    assert "more" in body
    lines = body.splitlines()
    table = [i for i, line in enumerate(lines) if line.startswith("| Metric |")]
    assert len(table) == 1
    # Every line from the header to the first blank line is a whole table row.
    end = lines.index("", table[0])
    assert all(line.startswith("|") and line.endswith("|") for line in lines[table[0] : end])
    assert lines[end + 1].startswith("and ")
    assert "more metric" in lines[end + 1]
    assert lines[-1].startswith("<sub>")
    assert "cut to fit GitHub's size limit" in body


# Plan test 5: with show_inputs=False no case input or output text appears.
def test_hidden_inputs_never_render_details(fail_story) -> None:
    s = fail_story
    secret = "CUSTOMER-PAN-4111111111111111 sk-live-abc"
    details = {"t011": [f"answer: expected 22, got 23 from {secret}"]}
    body = render_markdown(s.cmp, s.verdict, s.manifests, details=details)
    assert secret not in body
    assert "expected 22" not in body
    assert "Check details" not in body


def test_show_inputs_renders_escaped_details(fail_story) -> None:
    s = fail_story
    details = {"t011": ["answer: expected 22, got <b>23</b>"]}
    body = render_markdown(s.cmp, s.verdict, s.manifests, show_inputs=True, details=details)
    assert "Check details" in body
    assert "expected 22, got &lt;b&gt;23&lt;/b&gt;" in body
    assert "<b>" not in body


def test_suite_text_cannot_inject_markdown_html_links_or_mentions(pass_story) -> None:
    nasty = "@octocat <script>alert(1)</script> [x](https://evil.example) | **b** #12\nnext"
    delta = MetricDelta(
        metric=nasty,
        kind="binary",
        base=1.0,
        head=0.5,
        delta=-0.5,
        low=-0.6,
        high=-0.4,
        p_worse=1.0,
        n=30,
        flipped_to_fail=[nasty],
    )
    cmp = Comparison(
        deltas=[delta],
        added=[nasty],
        removed=[nasty],
        safety_failures=[nasty],
        notes=[nasty],
    )
    verdict = Verdict(status="fail", reasons=[nasty], exit_code=1)
    body = render_markdown(cmp, verdict, pass_story.manifests)
    assert "@octocat" not in body
    assert "<script>" not in body
    assert "[x](" not in body
    assert "\\[x\\](" in body
    assert "https://" not in body
    assert "**b**" not in body
    assert "#12" not in body
    row = next(line for line in body.splitlines() if line.startswith("| ") and "octocat" in line)
    header = next(line for line in body.splitlines() if line.startswith("| Metric |"))
    unescaped = lambda line: line.replace("\\|", "").count("|")  # noqa: E731
    assert unescaped(row) == unescaped(header)


def test_entity_heavy_ids_that_expand_on_escape_stay_under_limit(fail_story) -> None:
    ids = [f"{i:05d}" + "&<>|_*" * 26 for i in range(3000)]
    deltas = [
        MetricDelta(
            metric="&" * 160,
            kind="binary",
            base=1.0,
            head=0.0,
            delta=-1.0,
            low=-1.0,
            high=-1.0,
            p_worse=1.0,
            n=1,
            flipped_to_fail=ids,
            flipped_to_pass=ids,
        )
        for _ in range(300)
    ]
    cmp = Comparison(deltas=deltas, added=ids, removed=ids, safety_failures=ids, notes=ids)
    verdict = Verdict(status="fail", reasons=ids, exit_code=1)
    body = render_markdown(cmp, verdict, fail_story.manifests)
    assert len(body) < GITHUB_BODY_LIMIT


def test_final_clamp_if_budget_is_ever_wrong(fail_story, monkeypatch) -> None:
    from kasauti.report import markdown

    monkeypatch.setattr(markdown, "BODY_BUDGET", 10**8)
    monkeypatch.setattr(markdown, "LIST_CAP", 10**6)
    ids = [f"case-{i:06d}" + "x" * 100 for i in range(2000)]
    cmp = Comparison(deltas=fail_story.cmp.deltas, added=ids)
    body = render_markdown(cmp, fail_story.verdict, fail_story.manifests)
    assert len(body) < GITHUB_BODY_LIMIT
    assert body.startswith(marker_for("toy"))
    assert "cut to fit GitHub's size limit" in body


def test_rendering_is_deterministic(pass_story) -> None:
    assert _render(pass_story) == _render(pass_story)
