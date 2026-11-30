"""A plain, colour-free terminal summary of a comparison for local runs.

Suite-supplied strings go through :func:`kasauti.report.escape.plain_text`, so a
case id or metric name cannot carry terminal escape sequences or invisible
characters.
"""

from __future__ import annotations

from kasauti.models import Comparison, MetricDelta, Verdict
from kasauti.report.escape import plain_text
from kasauti.report.headlines import HEADLINES
from kasauti.report.numbers import percent
from kasauti.report.table import figures

LIST_CAP = 50
P_WORSE_TEXT = (
    "P(worse) is the evidence that head is worse at all, not the probability that the drop"
    " exceeds max_drop."
)


def render_text(cmp: Comparison, verdict: Verdict) -> str:
    """Verdict, reasons and one line per metric, ending with a newline."""
    lines = [
        f"Kasauti {HEADLINES[verdict.status]} (exit code {verdict.exit_code})",
        f"Error rate {percent(cmp.error_rate)}",
    ]
    lines += _listed("Reasons", verdict.reasons)
    lines += _listed(f"Safety failures ({len(cmp.safety_failures)})", cmp.safety_failures)
    if not cmp.deltas:
        lines.append("No metrics were compared.")
        return "\n".join(lines) + "\n"
    lines += ["Metrics:", *(f"  {_metric_line(d)}" for d in cmp.deltas), P_WORSE_TEXT]
    return "\n".join(lines) + "\n"


def _listed(title: str, items: list[str]) -> list[str]:
    """``title:`` then up to ``LIST_CAP`` items, or nothing when ``items`` is empty."""
    if not items:
        return []
    lines = [f"{title}:", *(f"  - {plain_text(item)}" for item in items[:LIST_CAP])]
    if len(items) > LIST_CAP:
        lines.append(f"  - and {len(items) - LIST_CAP} more")
    return lines


def _metric_line(d: MetricDelta) -> str:
    f = figures(d)
    approx = " (approximate)" if d.kind == "graded" else ""
    parts = [
        f"base {f['base']}",
        f"head {f['head']}",
        f"change {f['change']}",
        f"interval {f['interval']}{approx}",
        f"P(worse) {f['p_worse']}",
        f"detectable drop {f['detectable']}",
        f"n {f['n']}",
    ]
    if d.pass_k is not None:
        parts.append(f"pass^k {percent(d.pass_k)}")
    if d.consistency is not None:
        parts.append(f"consistency {percent(d.consistency)}")
    flags = " (corrected)" if d.corrected else ""
    if d.skipped_reason is not None:
        flags += f" (skipped: {plain_text(d.skipped_reason)})"
    return f"{plain_text(d.metric)} ({d.kind}){flags}: " + ", ".join(parts)
