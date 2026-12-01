"""A plain, colour-free terminal summary of a comparison for local runs.

Suite-supplied strings go through :func:`kasauti.report.escape.plain_text` (ids and
names) or :func:`kasauti.report.escape.plain_prose` (reasons), so a case id or metric
name cannot carry terminal escape sequences or invisible characters, and a reason is
never cut mid-clause.
"""

from __future__ import annotations

from collections.abc import Callable

from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.escape import plain_prose, plain_text
from kasauti.report.headlines import headline
from kasauti.report.numbers import detectable_word, percent
from kasauti.report.table import figures

LIST_CAP = 50
P_WORSE_TEXT = (
    "P(worse) is the evidence that head is worse at all, not the probability that the drop"
    " exceeds max_drop."
)
NOT_JUDGED_TEXT = "This run could not be judged, so no change is reported. Why:"


def render_text(cmp: Comparison, verdict: Verdict) -> str:
    """Verdict, reasons and one line per metric, ending with a newline.

    A run with status ``error`` shows each run's levels only, under the reasons it
    could not be judged.
    """
    judged = verdict.status != "error"
    lines = [
        f"Kasauti {plain_prose(headline(cmp, verdict))} (exit code {verdict.exit_code})",
        f"Error rate {percent(cmp.error_rate)}",
    ]
    title = "Reasons" if judged else NOT_JUDGED_TEXT.removesuffix(":")
    lines += _listed(title, verdict.reasons, plain_prose)
    lines += _listed(f"Safety failures ({len(cmp.safety_failures)})", cmp.safety_failures)
    unchecked = cmp.safety_unchecked
    lines += _listed(f"Safety cases not checked ({len(unchecked)})", unchecked)
    if not cmp.deltas:
        lines.append("No metrics were compared.")
    elif judged:
        lines += ["Metrics:", *(f"  {_metric_line(d)}" for d in cmp.deltas), P_WORSE_TEXT]
    else:
        lines += ["Levels:", *(f"  {_level_line(d)}" for d in cmp.deltas)]
    return "\n".join(lines) + "\n"


def _listed(title: str, items: list[str], render: Callable[[str], str] = plain_text) -> list[str]:
    """``title:`` then up to ``LIST_CAP`` items, or nothing when ``items`` is empty."""
    if not items:
        return []
    lines = [f"{title}:", *(f"  - {render(item)}" for item in items[:LIST_CAP])]
    if len(items) > LIST_CAP:
        lines.append(f"  - and {len(items) - LIST_CAP} more")
    return lines


def _level_line(d: MetricDelta) -> str:
    f = figures(d)
    return f"{plain_text(d.metric)}: base {f['base']}, head {f['head']}"


def _metric_line(d: MetricDelta) -> str:
    f = figures(d)
    approx = " (approximate)" if d.kind == "graded" else ""
    parts = [
        f"base {f['base']}",
        f"head {f['head']}",
        f"change {f['change']}",
        f"interval {f['interval']}{approx}",
        f"P(worse) {f['p_worse']}",
        f"detectable {detectable_word(d.metric)} {f['detectable']}",
        f"n {f['n']}",
    ]
    if d.pass_k is not None:
        parts.append(f"pass^k {percent(d.pass_k)}")
    if d.consistency is not None:
        parts.append(f"consistency {percent(d.consistency)}")
    flags = " (corrected)" if d.corrected else ""
    if d.skipped_reason is not None:
        flags += f" (skipped: {plain_prose(d.skipped_reason)})"
    return f"{plain_text(d.metric)} ({d.kind}){flags}: " + ", ".join(parts)
