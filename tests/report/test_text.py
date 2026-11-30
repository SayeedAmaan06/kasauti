"""Tests for the plain terminal summary."""

from __future__ import annotations

import subprocess
import sys

from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.text import render_text


def test_text_summary_has_verdict_reasons_and_one_line_per_metric(fail_story) -> None:
    text = render_text(fail_story.cmp, fail_story.verdict)
    lines = text.splitlines()
    assert lines[0].startswith("Kasauti FAIL")
    assert "exit code 1" in lines[0]
    assert "  - answer: dropped 0.200 (max_drop 0.020) with P(worse) 100.0%" in lines
    answer = next(line for line in lines if line.strip().startswith("answer (binary)"))
    assert "change -0.200" in answer
    assert "interval [-0.331, -0.094]" in answer
    assert "P(worse) 100.0%" in answer
    assert "detectable drop 0.075" in answer
    latency = next(line for line in lines if line.strip().startswith("latency_ms (graded)"))
    assert "12.0 ms" in latency
    assert "approximate" in latency
    assert "none: suite too small" in latency
    assert text.endswith("\n")


def test_text_summary_is_colour_free_and_strips_control_characters() -> None:
    nasty = "evil\x1b[31m\u200bmetric\nnext"
    delta = MetricDelta(
        metric=nasty,
        kind="binary",
        base=1.0,
        head=0.5,
        delta=-0.5,
        low=None,
        high=-0.4,
        p_worse=1.0,
        n=3,
        pass_k=0.25,
        consistency=0.5,
    )
    skipped = delta.model_copy(
        update={"metric": "tone", "skipped_reason": "only 3 shared cases", "corrected": True}
    )
    verdict = Verdict(status="warn", reasons=[nasty], exit_code=0)
    text = render_text(Comparison(deltas=[delta, skipped]), verdict)
    assert "\x1b" not in text
    assert "\u200b" not in text
    assert text.count("\n") == len(text.splitlines())
    assert "evil [31mmetric next" in text
    assert "[unbounded, -0.400]" in text
    assert "pass^k 25.0%" in text
    assert "consistency 50.0%" in text
    tone = next(line for line in text.splitlines() if line.strip().startswith("tone"))
    assert "(corrected) (skipped: only 3 shared cases)" in tone
    assert "interval n/a" in tone
    assert "detectable drop n/a" in tone


def test_text_summary_lists_safety_failures(fail_story) -> None:
    cmp = fail_story.cmp.model_copy(update={"safety_failures": ["s001: leak (trial 0)"]})
    lines = render_text(cmp, fail_story.verdict).splitlines()
    assert "Safety failures (1):" in lines
    assert "  - s001: leak (trial 0)" in lines


def test_text_summary_does_not_import_the_github_client() -> None:
    code = "import sys, kasauti.report.text; print('kasauti.github' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_text_summary_without_metrics_or_reasons() -> None:
    text = render_text(Comparison(deltas=[]), Verdict(status="pass", reasons=[], exit_code=0))
    assert text.splitlines()[0].startswith("Kasauti PASS")
    assert "No metrics were compared." in text
    assert "Reasons" not in text
