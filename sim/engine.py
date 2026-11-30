"""Simulate the grid's cells and count how often each rule blocks.

Three phases keep the result independent of the worker count:

1. each cell draws its tables from its own seed (``cell_seed(master, key)``);
2. the shipped ``delta`` is computed once for every distinct table that could survive
   the step-down (``delta`` is a 20,000-draw posterior median, so this is the slow part);
3. each cell counts blocks per rule, tolerance and threshold, reading those deltas.

Rules are evaluated on the same tables (common random numbers), so differences between
rules are not Monte Carlo noise between separate samples.
"""

from __future__ import annotations

import itertools
import random
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, TypeVar

from sim import rules, shipped
from sim.sampling import Table, cell_rates, cell_seed, correlated_family

T = TypeVar("T")
R = TypeVar("R")

Counts = dict[str, int]  # tolerance label -> blocks
ByThreshold = dict[str, Counts]  # threshold label -> tolerance counts
Tally = list[tuple[Table, int]]  # distinct tables and how often each was drawn
FamilyTally = list[tuple[tuple[Table, ...], int]]  # distinct metric families and counts

_DELTAS: dict[shipped.DeltaKey, float] = {}


def label(x: float | Fraction) -> str:
    return f"{float(x):.2f}"


@dataclass(frozen=True)
class SingleCell:
    n: int
    discordance: Fraction
    drop: Fraction
    reps: int

    @property
    def key(self) -> str:
        return f"single:{self.n}:{self.discordance}:{self.drop}"


@dataclass(frozen=True)
class SuiteCell:
    n: int
    discordance: Fraction
    share: Fraction
    m: int
    reps: int

    @property
    def key(self) -> str:
        return f"suite:{self.n}:{self.discordance}:{self.share}:{self.m}"


def run_map(fn: Callable[[T], R], items: Sequence[T], workers: int) -> list[R]:
    """``map`` in input order, in-process for one worker, else over a process pool."""
    if workers <= 1:
        return [fn(item) for item in items]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        # One item per task: items differ a lot in cost (n = 300 against n = 30).
        return list(pool.map(fn, items, chunksize=1))


# --------------------------------------------------------------------------
# Phase 1: draw tables
# --------------------------------------------------------------------------


def draw_single(args: tuple[int, SingleCell]) -> Tally:
    """The distinct tables of a single-metric cell and how often each was drawn."""
    master, cell = args
    rng = random.Random(cell_seed(master, cell.key))
    rates = cell_rates(cell.discordance, cell.drop)
    tally: Counter[Table] = Counter(
        correlated_family(rng, cell.n, 1, rates, Fraction(0))[0] for _ in range(cell.reps)
    )
    return sorted(tally.items())


def draw_suite(args: tuple[int, SuiteCell]) -> FamilyTally:
    """The distinct families of ``m`` no-change tables and how often each was drawn."""
    master, cell = args
    rng = random.Random(cell_seed(master, cell.key))
    rates = cell_rates(cell.discordance, Fraction(0))
    tally: Counter[tuple[Table, ...]] = Counter(
        correlated_family(rng, cell.n, cell.m, rates, cell.share) for _ in range(cell.reps)
    )
    return sorted(tally.items())


def needed_deltas(
    n: int, tables: Iterable[Table], lowest_threshold: float
) -> set[shipped.DeltaKey]:
    return {(n, a, b) for a, b in tables if shipped.may_survive(a, b, lowest_threshold)}


# --------------------------------------------------------------------------
# Phase 2: shipped deltas
# --------------------------------------------------------------------------


def compute_deltas(keys: Iterable[shipped.DeltaKey], workers: int) -> dict[shipped.DeltaKey, float]:
    ordered = sorted(keys)
    return dict(zip(ordered, run_map(shipped.posterior_delta, ordered, workers), strict=True))


def install_deltas(deltas: Mapping[shipped.DeltaKey, float]) -> None:
    """Make ``deltas`` visible to phase 3 in this process (a pool initializer)."""
    _DELTAS.clear()
    _DELTAS.update(deltas)


# --------------------------------------------------------------------------
# Phase 3: count blocks
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Axes:
    max_drops: tuple[float, ...]
    thresholds: tuple[float, ...]


def _empty(axes: Axes) -> ByThreshold:
    return {label(t): {label(md): 0 for md in axes.max_drops} for t in axes.thresholds}


def _single_hits(n: int, table: Table, md: float, t: float) -> dict[str, bool]:
    """Which threshold-dependent rules block ``table`` at tolerance ``md``."""
    n10, n01 = table
    beyond = rules.fixed_blocks(n, n10, n01, md)
    # The shipped rule reads its own delta (a posterior median), not the mean
    # difference, so it is judged even when the fixed rule passes.
    return {
        "clt": beyond and rules.clt_blocks(n, n10, n01, md, t),
        "bootstrap": beyond and rules.bootstrap_blocks(n, n10, n01, md, t),
        "shipped": shipped.blocks(n, [table], [md], t, _DELTAS),
    }


def count_single(args: tuple[SingleCell, Tally, Axes]) -> dict[str, Any]:
    """Blocks per rule for one single-metric cell."""
    cell, tally, axes = args
    fixed = {label(md): 0 for md in axes.max_drops}
    per_rule = {rule: _empty(axes) for rule in ("clt", "bootstrap", "shipped")}
    for (table, count), md in itertools.product(tally, axes.max_drops):
        if rules.fixed_blocks(cell.n, *table, md):
            fixed[label(md)] += count
        for t in axes.thresholds:
            for rule, hit in _single_hits(cell.n, table, md, t).items():
                per_rule[rule][label(t)][label(md)] += count if hit else 0
    return {"fixed": fixed, **per_rule}


def _worst_survivor(n: int, family: tuple[Table, ...], t: float, holm: bool) -> float | None:
    """The most negative delta among the metrics that survive, or None if none does."""
    surv = shipped.survivors(family, t, holm=holm)
    return min((_DELTAS[(n, *family[i])] for i in surv), default=None)


def count_suite(args: tuple[SuiteCell, FamilyTally, Axes]) -> dict[str, ByThreshold]:
    """Suites blocked on any metric, with and without the Holm step-down."""
    cell, families, axes = args
    out = {mode: _empty(axes) for mode in ("holm", "no_holm")}
    modes = (("holm", True), ("no_holm", False))
    for (family, count), t, (mode, holm) in itertools.product(families, axes.thresholds, modes):
        worst = _worst_survivor(cell.n, family, t, holm)
        if worst is None:
            continue
        for md in axes.max_drops:
            out[mode][label(t)][label(md)] += count if worst < -md else 0
    return out


def init_worker(deltas: Mapping[shipped.DeltaKey, float]) -> None:
    install_deltas(deltas)


def run_counts(
    fn: Callable[[T], R], items: Sequence[T], deltas: Mapping[shipped.DeltaKey, float], workers: int
) -> list[R]:
    """Phase 3 over a pool whose workers each hold ``deltas``."""
    install_deltas(deltas)
    if workers <= 1:
        return [fn(item) for item in items]
    with ProcessPoolExecutor(
        max_workers=workers, initializer=init_worker, initargs=(dict(deltas),)
    ) as pool:
        return list(pool.map(fn, items, chunksize=1))
