"""The metric table of the PR comment, with the notes that explain it."""

from __future__ import annotations

from collections.abc import Sequence

from kasauti.models import LOWER_IS_BETTER, MetricDelta
from kasauti.report import numbers
from kasauti.report.budget import MORE_RESERVE, Budget, cost
from kasauti.report.escape import escape_text
from kasauti.report.skips import FLIPS_NOT_LISTED

METRIC_CAP = 100
APPROX_MARK = "†"

# Stated as AGENTS.md "The drop rule, stated exactly" gives it.
P_WORSE_NOTE = (
    "P(worse) is the evidence that head is worse at all; it is not the probability that the"
    " drop exceeds `max_drop`. A metric fails on a drop when its change is below `-max_drop`"
    " and P(worse) is at least `p_threshold` after the Holm step-down."
)
LEGEND = (
    "n counts the units (cases, or clusters of cases) present in both runs. Base and Head are"
    " each run's own levels over all its cases; Change is head minus base over the shared"
    " units only. P(worse) is n/a when nothing changed."
)
DETECTABLE_NOTE = "Detectable change is the smallest drop the suite would catch."
DETECTABLE_RISE_NOTE = (
    "Detectable change is the smallest drop the suite would catch; for `cost_usd` and"
    " `latency_ms` it is the smallest rise."
)
ALL_TRIALS_HEADER = "pass^k (all trials pass)"
CONSISTENCY_HEADER = "Consistency (trials agree)"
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
    columns += ["Detectable change", "n"]
    columns += ([ALL_TRIALS_HEADER] if show_k else []) + ([CONSISTENCY_HEADER] if show_c else [])
    rows = [_row(_cells(d, show_k, show_c)) for d in deltas[:METRIC_CAP]]
    return _table(columns, rows, len(deltas), _notes(deltas), budget)


def level_table(deltas: Sequence[MetricDelta], budget: Budget) -> list[str]:
    """Each run's level per metric, nothing more: for a run that could not be judged."""
    if not deltas:
        return []
    rows = []
    for d in deltas[:METRIC_CAP]:
        f = _escaped(figures(d))
        rows.append(_row([_name(d), f["base"], f["head"]]))
    return _table(["Metric", "Base", "Head"], rows, len(deltas), [], budget)


def _table(
    columns: list[str], rows: list[str], total: int, tail: list[str], budget: Budget
) -> list[str]:
    """Header, the rows that fit, an "and N more" line, then ``tail``."""
    head = ["", "### Metrics", "", _row(columns), _row(["---"] * len(columns))]
    reserve = MORE_RESERVE + cost(tail)
    if not budget.fits(head, reserve=reserve + MORE_RESERVE):
        budget.truncated = True
        return []
    lines = budget.take(head)
    shown = 0
    for row in rows:
        if not budget.fits([row], reserve=reserve):
            budget.truncated = True
            break
        lines += budget.take([row])
        shown += 1
    if shown < total:
        lines += budget.take(["", f"and {total - shown} more metric(s) not shown"])
    return lines + budget.take(tail)


def figures(d: MetricDelta) -> dict[str, str]:
    """The formatted numbers of one metric, shared by the table and the terminal summary.

    A skipped comparison (or one with no shared units) shows ``n/a`` for every change
    figure, so it cannot read as a regression; with ``n == 0`` there is no base level.
    """
    rate, na = numbers.is_rate(d), numbers.NOT_AVAILABLE
    skipped = numbers.skipped(d)
    no_change = all(numbers.rounds_to_zero(x, rate=rate) for x in (d.delta, d.low, d.high))
    return {
        "base": na if d.n == 0 else numbers.value(d.base, d.metric, rate=rate),
        "head": numbers.value(d.head, d.metric, rate=rate),
        "change": na if skipped else numbers.signed(d.delta, d.metric, rate=rate),
        "interval": na if skipped else numbers.interval(d.low, d.high, d.metric, rate=rate),
        "p_worse": na if skipped or no_change else numbers.percent(d.p_worse),
        "detectable": numbers.detectable(d),
        "n": str(d.n),
    }


def _notes(deltas: Sequence[MetricDelta]) -> list[str]:
    rises = any(d.metric in LOWER_IS_BETTER for d in deltas)
    notes = ["", LEGEND, "", P_WORSE_NOTE, "", DETECTABLE_RISE_NOTE if rises else DETECTABLE_NOTE]
    if any(d.kind == "graded" for d in deltas):
        notes += ["", APPROX_NOTE]
    if any(d.skipped_reason is not None for d in deltas):
        notes += ["", FLIPS_NOT_LISTED]
    return notes


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def _name(d: MetricDelta) -> str:
    name = escape_text(d.metric)
    if d.corrected:
        name += " (corrected)"
    if d.skipped_reason is not None:
        name += " (skipped)"
    return name


def _escaped(f: dict[str, str]) -> dict[str, str]:
    # Escape the dollar sign of costs, so GitHub cannot read two cells as inline math.
    return {key: text.replace("$", "\\$") for key, text in f.items()}


def _cells(d: MetricDelta, show_k: bool, show_c: bool) -> list[str]:
    f = _escaped(figures(d))
    # The mark sits on the kind: it covers both P(worse) and the interval.
    kind = escape_text(d.kind) + (f" {APPROX_MARK}" if d.kind == "graded" else "")
    cells = [_name(d), kind, f["base"], f["head"], f["change"], f["interval"]]
    cells += [f["p_worse"], f["detectable"], f["n"]]
    if show_k:
        cells.append(numbers.percent(d.pass_k))
    if show_c:
        cells.append(numbers.percent(d.consistency))
    return cells
