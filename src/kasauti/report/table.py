"""The metric table of the PR comment, with the notes that explain it."""

from __future__ import annotations

from collections.abc import Sequence

from kasauti.models import MetricDelta
from kasauti.report import numbers
from kasauti.report.budget import MORE_RESERVE, Budget, cost
from kasauti.report.escape import escape_text

METRIC_CAP = 100
APPROX_MARK = "†"

# Stated as AGENTS.md "The drop rule, stated exactly" gives it.
P_WORSE_NOTE = (
    "P(worse) is the evidence that head is worse at all; it is not the probability that the"
    " drop exceeds `max_drop`. A metric fails on a drop when its change is below `-max_drop`"
    " and P(worse) is at least `p_threshold` after the Holm step-down."
)
APPROX_NOTE = (
    f"{APPROX_MARK} Graded metric: P(worse) comes from a seeded sign-flip permutation test"
    " and the interval is an approximate t interval."
)


def metric_table(deltas: Sequence[MetricDelta], budget: Budget) -> list[str]:
    """The table, at most ``METRIC_CAP`` rows that fit, then its notes."""
    if not deltas:
        return budget.take(["", "_No metrics were compared._"])
    show_k = any(d.pass_k is not None for d in deltas)
    show_c = any(d.consistency is not None for d in deltas)
    columns = ["Metric", "Kind", "Base", "Head", "Change", "Interval", "P(worse)"]
    columns += ["Detectable drop", "n"]
    columns += (["pass^k"] if show_k else []) + (["Consistency"] if show_c else [])
    head = ["", "### Metrics", "", _row(columns), _row(["---"] * len(columns))]
    tail = _notes(deltas)
    reserve = MORE_RESERVE + cost(tail)
    if not budget.fits(head, reserve=reserve + MORE_RESERVE):
        budget.truncated = True
        return []
    lines = budget.take(head)
    shown = 0
    for delta in deltas[:METRIC_CAP]:
        row = _row(_cells(delta, show_k, show_c))
        if not budget.fits([row], reserve=reserve):
            budget.truncated = True
            break
        lines += budget.take([row])
        shown += 1
    if shown < len(deltas):
        lines += budget.take(["", f"and {len(deltas) - shown} more metric(s) not shown"])
    return lines + budget.take(tail)


def figures(d: MetricDelta) -> dict[str, str]:
    """The formatted numbers of one metric, shared by the table and the terminal summary."""
    return {
        "base": numbers.value(d.base, d.metric),
        "head": numbers.value(d.head, d.metric),
        "change": numbers.signed(d.delta, d.metric),
        "interval": numbers.delta_interval(d),
        "p_worse": numbers.percent(d.p_worse),
        "detectable": numbers.detectable(d),
        "n": str(d.n),
    }


def _notes(deltas: Sequence[MetricDelta]) -> list[str]:
    notes = ["", P_WORSE_NOTE]
    if any(d.kind == "graded" for d in deltas):
        notes += ["", APPROX_NOTE]
    return notes


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _cells(d: MetricDelta, show_k: bool, show_c: bool) -> list[str]:
    name = escape_text(d.metric)
    if d.corrected:
        name += " (corrected)"
    if d.skipped_reason is not None:
        name += " (skipped)"
    # Escape the dollar sign of costs, so GitHub cannot read two cells as inline math.
    f = {key: text.replace("$", "\\$") for key, text in figures(d).items()}
    # The mark sits on the kind: it covers both P(worse) and the interval.
    kind = escape_text(d.kind) + (f" {APPROX_MARK}" if d.kind == "graded" else "")
    cells = [name, kind, f["base"], f["head"], f["change"], f["interval"]]
    cells += [f["p_worse"], f["detectable"], f["n"]]
    if show_k:
        cells.append(numbers.percent(d.pass_k))
    if show_c:
        cells.append(numbers.percent(d.consistency))
    return cells
