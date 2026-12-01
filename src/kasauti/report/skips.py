"""Skipped comparisons in the report: each skipped metric and reason said once.

Two modules word the same skip differently: :func:`kasauti.aggregate.skip_notes`
writes ``comparison rule skipped for <m1>, <m2>: <why>`` and :mod:`kasauti.gate`
writes ``<metric>: comparison rule skipped: <why>``. Lines are compared on the
(metric, reason) pairs they name, not on their wording.
"""

from __future__ import annotations

from collections.abc import Sequence

from kasauti.models import Comparison, MetricDelta
from kasauti.report.headlines import SKIPPED_RULE

FLIPS_NOT_LISTED = "Flipped cases are not listed for skipped comparisons."
COMPARE_PREFIX = "comparison rule skipped for "
GATE_MARK = f": {SKIPPED_RULE}"

Pair = tuple[str, str]


def skip_pairs(line: str, deltas: Sequence[MetricDelta]) -> set[Pair]:
    """The (metric, reason) pairs a skip line names; empty for any other line."""
    if line.startswith(COMPARE_PREFIX):
        rest = line.removeprefix(COMPARE_PREFIX)
        metrics, reason = _split_reason(rest, deltas)
        return {(metric, reason) for metric in metrics.split(", ")}
    metric, mark, reason = line.partition(GATE_MARK)
    if mark and metric and reason:
        return {(metric, reason)}
    return set()


def _split_reason(rest: str, deltas: Sequence[MetricDelta]) -> tuple[str, str]:
    """Split ``<metrics>: <reason>``, preferring a known reason (it may hold ``: ``)."""
    for d in deltas:
        reason = d.skipped_reason
        if reason is not None and rest.endswith(f": {reason}"):
            return rest.removesuffix(f": {reason}"), reason
    metrics, _, reason = rest.partition(": ")
    return metrics, reason


def gate_line(pair: Pair) -> str:
    """One skip in the gate's wording."""
    return f"{pair[0]}: {SKIPPED_RULE}{pair[1]}"


def dedupe_notes(cmp: Comparison, reasons: Sequence[str]) -> list[str]:
    """Notes and skipped comparisons, each said once, leaving out what a reason says.

    A skip line naming only pairs already said is dropped; one naming some new pairs
    is replaced by one gate-worded line per new pair. Other lines are dropped only
    when an earlier note repeats them or a reason contains them.
    """
    said: set[Pair] = set()
    for reason in reasons:
        said |= skip_pairs(reason, cmp.deltas)
    skipped = [
        gate_line((d.metric, d.skipped_reason)) for d in cmp.deltas if d.skipped_reason is not None
    ]
    notes: list[str] = []
    for note in [*cmp.notes, *skipped]:
        pairs = skip_pairs(note, cmp.deltas)
        if not pairs:
            if note not in notes and not any(note in reason for reason in reasons):
                notes.append(note)
            continue
        fresh = [pair for pair in _ordered(pairs, note) if pair not in said]
        said |= pairs
        if len(fresh) == len(pairs):
            notes.append(note)
        else:
            notes += [gate_line(pair) for pair in fresh]
    return notes


def _ordered(pairs: set[Pair], line: str) -> list[Pair]:
    """``pairs`` in the order their metric first appears in ``line``."""
    return sorted(pairs, key=lambda pair: (line.find(pair[0]), pair[0]))
