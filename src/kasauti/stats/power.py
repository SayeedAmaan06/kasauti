"""Power analysis: the smallest drop a paired pass-or-fail suite can detect."""

from __future__ import annotations

import math
import random

from kasauti.stats._special import betainc
from kasauti.stats.paired import PRIOR


def _p_worse_exact(n10: int, n01: int) -> float:
    """``paired_binary``'s ``p_worse`` in the limit of infinitely many draws.

    Under the Dirichlet posterior, ``p01 / (p01 + p10)`` is Beta(n01 + 1/2, n10 + 1/2),
    so ``P(p01 < p10) = I_{1/2}(n01 + 1/2, n10 + 1/2)``.
    """
    return betainc(0.5, n01 + PRIOR, n10 + PRIOR)


def _min_n10(n01: int, max_n10: int, p_threshold: float) -> int | None:
    """Smallest ``n10 <= max_n10`` whose ``p_worse`` reaches the threshold, or None.

    ``p_worse`` rises monotonically with ``n10``, so a bisection finds it.
    """
    if _p_worse_exact(max_n10, n01) < p_threshold:
        return None
    low, high = -1, max_n10  # p_worse(low) < threshold <= p_worse(high)
    while high - low > 1:
        mid = (low + high) // 2
        if mid >= 0 and _p_worse_exact(mid, n01) >= p_threshold:
            high = mid
        else:
            low = mid
    return high


def _critical_drop(
    rng: random.Random, n: int, discordance: float, needed: dict[int, int | None], thr: float
) -> float:
    """Simulate one suite and return the smallest true drop it would flag.

    Each unit draws one uniform ``u``. Head-only passes are ``u < d/2`` and base-only
    passes are ``d/2 <= u < d + drop``, so the base-only count grows with the drop
    while every other draw stays fixed (common random numbers). The suite is flagged
    once ``needed`` base-only passes fall in that window, i.e. once ``d + drop``
    exceeds the ``needed``-th smallest of the remaining uniforms. That order statistic
    of ``m`` uniforms on ``[d/2, 1)`` is drawn directly from a Beta distribution.
    """
    half = discordance / 2.0
    n01 = sum(rng.random() < half for _ in range(n))
    rest = n - n01
    if n01 not in needed:
        needed[n01] = _min_n10(n01, rest, thr)
    need = needed[n01]
    if need is None:
        return math.inf
    if need == 0:
        return 0.0
    order_stat = half + (1.0 - half) * rng.betavariate(need, rest - need + 1)
    return max(0.0, order_stat - discordance)


def detectable_drop(
    n: int,
    discordance: float,
    *,
    power: float = 0.8,
    seed: int = 0,
    p_threshold: float = 0.95,
    draws: int = 2000,
) -> float:
    """Smallest true drop a suite of ``n`` paired pass-or-fail units would flag.

    Follows Miller 2024 (arXiv 2411.00640), who asks every comparison to state its
    power, and uses the paired Dirichlet posterior of Bowyer et al., ICML 2025
    (arXiv 2503.01747). ``discordance`` is the base rate at which head and base
    disagree with no real change (split evenly between the two directions). A true
    drop ``x`` adds ``x`` to the base-only-passes rate, so ``p10 = d/2 + x`` and
    ``p01 = d/2``. A run is flagged when ``p_worse >= p_threshold``. The result is the
    smallest ``x`` flagged in at least ``power`` of ``draws`` simulated suites.

    Speed: ``draws`` here counts simulated suites, not posterior draws. Each suite's
    ``p_worse`` is computed exactly as ``I_{1/2}(n01 + 1/2, n10 + 1/2)``, the limit of
    ``paired_binary``'s Monte Carlo share, so no posterior sampling is needed. With
    common random numbers each suite is flagged for every drop above its own critical
    drop, so power rises monotonically with the drop and the search over drops is a
    single sort. n = 300 runs in well under a second. Same seed, same result.

    Returns ``math.inf`` when no feasible drop (up to ``1 - discordance``) is flagged
    often enough, as happens for very small suites.
    """
    if n < 1:
        raise ValueError("detectable_drop: n must be at least 1")
    if not 0.0 <= discordance < 1.0:
        raise ValueError("detectable_drop: discordance must lie in [0, 1)")
    if not 0.0 < power < 1.0:
        raise ValueError("detectable_drop: power must lie strictly between 0 and 1")
    if not 0.5 <= p_threshold < 1.0:
        raise ValueError("detectable_drop: p_threshold must lie in [0.5, 1)")
    if draws < 1:
        raise ValueError("detectable_drop: draws must be at least 1")
    rng = random.Random(seed)  # noqa: S311 - seeded statistical sampling, not crypto
    needed: dict[int, int | None] = {}
    critical = sorted(
        _critical_drop(rng, n, discordance, needed, p_threshold) for _ in range(draws)
    )
    # Round first so float noise (0.7 * 10 == 7.000000000000001) cannot shift the index.
    return critical[math.ceil(round(power * draws, 9)) - 1]
