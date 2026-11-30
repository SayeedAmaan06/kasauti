"""Rule 4, the shipped drop rule, as a fast path over paired tables.

The gate fails a metric when ``delta < -max_drop`` and the metric survives the Holm
step-down over all gated metrics with ``p = 1 - p_worse`` and
``alpha = 1 - p_threshold`` (AGENTS.md, "The drop rule, stated exactly"). This module
calls the shipped functions for every number that decides it:

- ``p_worse`` is ``kasauti.stats.paired.binary_p_worse`` (the exact closed form);
- ``delta`` is ``kasauti.stats.paired.paired_binary(...).delta`` with the gate's own
  ``draws`` and ``seed``, a Monte Carlo posterior median that depends only on the table;
- the step-down is ``kasauti.stats.multiple.holm_reject``.

What it skips is building ``RunResult`` objects, aggregation and the reports, and it
caches ``delta`` per table. ``sim.verify`` checks it against ``compare`` plus ``decide``.
"""

from __future__ import annotations

import functools
from collections.abc import Mapping, Sequence

from kasauti.models import GateSpec
from kasauti.stats.multiple import holm_reject
from kasauti.stats.paired import binary_p_worse, paired_binary
from sim.sampling import Table

# The gate's defaults; the study uses them so the fast path matches a default config.
GATE_DRAWS = GateSpec().draws
GATE_SEED = GateSpec().seed

DeltaKey = tuple[int, int, int]  # (n, n10, n01)


@functools.lru_cache(maxsize=500_000)
def p_worse(n10: int, n01: int) -> float:
    """The shipped ``p_worse`` of a paired binary table."""
    return binary_p_worse(n10, n01)


def posterior_delta(key: DeltaKey) -> float:
    """The shipped ``delta`` for ``(n, n10, n01)``: slow (about 50 ms), so callers cache it."""
    n, n10, n01 = key
    return paired_binary(n - n10 - n01, n10, n01, 0, draws=GATE_DRAWS, seed=GATE_SEED).delta


def may_survive(n10: int, n01: int, p_threshold: float) -> bool:
    """Whether a table could survive the step-down at ``p_threshold`` in any family.

    Holm never rejects a p-value above ``alpha``, so a table with ``1 - p_worse > alpha``
    can never block and its ``delta`` is never needed.
    """
    return 1.0 - p_worse(n10, n01) <= 1.0 - p_threshold


def survivors(family: Sequence[Table], p_threshold: float, *, holm: bool) -> list[int]:
    """Indices of the metrics whose evidence is strong enough to block.

    With ``holm`` this is the shipped step-down; without it each metric is judged alone
    at ``1 - p_worse <= 1 - p_threshold`` (the rule before suite-level control).
    """
    alpha = 1.0 - p_threshold
    p_values = [1.0 - p_worse(n10, n01) for n10, n01 in family]
    m = len(p_values)
    if not holm:
        return [i for i, p in enumerate(p_values) if p <= alpha]
    if m == 0 or min(p_values) > alpha / m:
        return []  # Holm's first step fails: nothing is rejected
    return [i for i, rejected in enumerate(holm_reject(p_values, alpha)) if rejected]


def blocks(
    n: int,
    family: Sequence[Table],
    max_drops: Sequence[float],
    p_threshold: float,
    deltas: Mapping[DeltaKey, float],
    *,
    holm: bool = True,
) -> bool:
    """Whether the shipped gate fails a suite whose gated metrics have these tables.

    ``max_drops[i]`` is metric ``i``'s tolerance. ``deltas`` must hold every surviving
    table's ``delta``; a missing one raises ``KeyError`` rather than guessing.
    """
    for i in survivors(family, p_threshold, holm=holm):
        n10, n01 = family[i]
        if deltas[(n, n10, n01)] < -max_drops[i]:
            return True
    return False
