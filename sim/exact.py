"""Exact single-metric false-block rates on a fine grid, without simulation.

With no real change and no tolerance, the shipped rule blocks a single metric when
``p_worse >= p_threshold`` (through ``1 - p_worse <= 1 - p_threshold``, as Holm with one
metric reads it) and the posterior median ``delta`` is negative. This module computes the
probability of the first condition exactly. It is an upper bound on the shipped
false-block rate at ``max_drop = 0`` and, on the simulated grid, equal to it up to
Monte Carlo noise, because ``delta`` is negative whenever ``p_worse`` is that high.

Given the discordant count ``K ~ Binomial(n, d)``, the base-only count is
``Binomial(K, 1/2)`` and ``p_worse`` rises with it, so the rule passes the evidence half
exactly when the base-only count reaches a critical value ``c(K)``. The rate is
``sum_K P(K) * P(Binomial(K, 1/2) >= c(K))``: no Monte Carlo error, and cheap enough to
sweep every suite size from 20 to 300 and discordance from 0.02 to 0.30.
"""

from __future__ import annotations

import functools
import math

from sim import shipped


@functools.lru_cache(maxsize=4096)
def _critical(k: int, p_threshold: float) -> int:
    """Smallest base-only count of ``k`` discordant units that passes, or ``k + 1``."""
    alpha = 1.0 - p_threshold
    for n10 in range(k // 2, k + 1):
        if 1.0 - shipped.p_worse(n10, k - n10) <= alpha:
            return n10
    return k + 1


def _log_binom(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


@functools.lru_cache(maxsize=4096)
def _half_tail(k: int, c: int) -> float:
    """``P(Binomial(k, 1/2) >= c)``, exactly in integers then rounded once."""
    if c > k:
        return 0.0
    hits: int = sum(math.comb(k, j) for j in range(max(c, 0), k + 1))
    return hits / (1 << k)


def evidence_rate(n: int, discordance: float, p_threshold: float) -> float:
    """``P(p_worse survives at p_threshold)`` for one no-change metric."""
    log_d, log_nd = math.log(discordance), math.log1p(-discordance)
    total = 0.0
    for k in range(1, n + 1):
        lp = _log_binom(n, k) + k * log_d + (n - k) * log_nd
        if lp < -60.0:
            continue
        total += math.exp(lp) * _half_tail(k, _critical(k, p_threshold))
    return total


def fine_sweep(
    thresholds: tuple[float, ...], sizes: tuple[int, ...], discordances: tuple[float, ...]
) -> dict[str, object]:
    """The worst exact evidence rate over a fine grid of sizes and discordances."""
    rows: list[dict[str, object]] = []
    for t in thresholds:
        worst, at = max((evidence_rate(n, d, t), (n, d)) for n in sizes for d in discordances)
        rows.append(
            {"threshold": f"{t:.2f}", "worst": round(worst, 6), "n": at[0], "discordance": at[1]}
        )
    grid = {
        "sizes": [min(sizes), max(sizes)],
        "discordances": [min(discordances), max(discordances)],
        "points": len(sizes) * len(discordances),
    }
    return {"grid": grid, "per_threshold": rows}


def grid_rate(n: int, discordance: str, t: str) -> float:
    """The exact evidence rate for a simulated cell, keyed by its JSON labels."""
    return evidence_rate(n, float(discordance), float(t))
