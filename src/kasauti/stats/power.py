"""Power analysis: the smallest drop a paired suite can detect under the full drop rule.

The gate fails a metric on a drop when ``p_worse >= p_threshold`` and the point estimate
is beyond the tolerance, ``delta < -max_drop``. Both functions here model both parts.
"""

from __future__ import annotations

import math
import random

from kasauti.stats._binomial import binomial_variate
from kasauti.stats._special import t_ppf
from kasauti.stats.paired import binary_p_worse


def _min_n10(n01: int, max_n10: int, p_threshold: float) -> int | None:
    """Smallest ``n10 <= max_n10`` whose ``p_worse`` reaches the threshold, or None.

    ``p_worse`` rises monotonically with ``n10``, so a bisection finds it.
    """
    if binary_p_worse(max_n10, n01) < p_threshold:
        return None
    low, high = -1, max_n10  # p_worse(low) < threshold <= p_worse(high)
    while high - low > 1:
        mid = (low + high) // 2
        if mid >= 0 and binary_p_worse(mid, n01) >= p_threshold:
            high = mid
        else:
            low = mid
    return high


def _min_n10_beyond(n01: int, n: int, max_drop: float) -> int:
    """Smallest ``n10`` whose raw paired change is below ``-max_drop``.

    The gate's change is the raw difference on shared units, ``(n01 - n10) / n``, so
    the condition is ``n10 > n01 + max_drop * n``.
    """
    # Round first so float noise (0.1 * 102 == 10.200000000000001) cannot shift the floor.
    return math.floor(round(n01 + max_drop * n, 9)) + 1


def _needed_n10(n01: int, n: int, p_threshold: float, max_drop: float) -> int | None:
    """Smallest base-only count that the full drop rule flags, or None if none can."""
    by_p = _min_n10(n01, n - n01, p_threshold)
    if by_p is None:
        return None
    need = max(by_p, _min_n10_beyond(n01, n, max_drop))
    return need if need <= n - n01 else None


def _critical_drop(
    rng: random.Random,
    n: int,
    discordance: float,
    needed: dict[int, int | None],
    rule: tuple[float, float],
) -> float:
    """Simulate one suite and return the smallest true drop it would flag.

    Each unit has one uniform ``u``. Head-only passes are ``u < d/2`` and base-only
    passes are ``d/2 <= u < d + drop``, so the base-only count grows with the drop
    while every other draw stays fixed (common random numbers). The suite is flagged
    once ``needed`` base-only passes fall in that window, i.e. once ``d + drop``
    exceeds the ``needed``-th smallest of the remaining uniforms. That order statistic
    of ``m`` uniforms on ``[d/2, 1)`` is drawn directly from a Beta distribution, and the
    head-only count is drawn directly from its binomial distribution.
    """
    p_threshold, max_drop = rule
    half = discordance / 2.0
    n01 = binomial_variate(rng, n, half)  # the count of n draws below d/2, in one step
    rest = n - n01
    if n01 not in needed:
        needed[n01] = _needed_n10(n01, n, p_threshold, max_drop)
    need = needed[n01]
    if need is None:
        return math.inf
    if need == 0:
        return 0.0
    order_stat = half + (1.0 - half) * rng.betavariate(need, rest - need + 1)
    return max(0.0, order_stat - discordance)


def _check_common(name: str, power: float, p_threshold: float, max_drop: float) -> None:
    if not 0.0 < power < 1.0:
        raise ValueError(f"{name}: power must lie strictly between 0 and 1")
    if not 0.5 <= p_threshold < 1.0:
        raise ValueError(f"{name}: p_threshold must lie in [0.5, 1)")
    if not 0.0 <= max_drop < 1.0:
        raise ValueError(f"{name}: max_drop must lie in [0, 1)")


def detectable_drop(
    n: int,
    discordance: float,
    *,
    power: float = 0.8,
    seed: int = 0,
    p_threshold: float = 0.95,
    draws: int = 2000,
    max_drop: float = 0.0,
) -> float:
    """Smallest true drop a suite of ``n`` paired pass-or-fail units would fail on.

    Follows Miller 2024 (arXiv 2411.00640), who asks every comparison to state its
    power, and uses the paired Dirichlet posterior of Bowyer et al., ICML 2025
    (arXiv 2503.01747). ``discordance`` is the base rate at which head and base
    disagree with no real change (split evenly between the two directions). A true
    drop ``x`` adds ``x`` to the base-only-passes rate, so ``p10 = d/2 + x`` and
    ``p01 = d/2``. A simulated suite is flagged only under the gate's full drop rule:
    ``p_worse >= p_threshold`` and ``delta < -max_drop``. The result is the smallest
    ``x`` flagged in at least ``power`` of ``draws`` simulated suites, so it is the blind
    spot of the rule as the gate applies it, tolerance included.

    Speed: ``draws`` here counts simulated suites, not posterior draws. ``p_worse`` is
    ``paired_binary``'s exact closed form, and ``delta`` is the raw paired difference
    ``(n01 - n10) / n`` that ``kasauti.compare`` reports. Both conditions rise with the
    base-only count, so each suite has one critical count and, with common random
    numbers, one critical drop: power rises monotonically with the drop and the search
    is a single sort. n = 300 runs in well under half a second. Same seed, same result.

    Returns ``math.inf`` when no feasible drop (up to ``1 - discordance``) is flagged
    often enough, as happens for very small suites.
    """
    if n < 1:
        raise ValueError("detectable_drop: n must be at least 1")
    if not 0.0 <= discordance < 1.0:
        raise ValueError("detectable_drop: discordance must lie in [0, 1)")
    _check_common("detectable_drop", power, p_threshold, max_drop)
    if draws < 1:
        raise ValueError("detectable_drop: draws must be at least 1")
    rng = random.Random(seed)  # noqa: S311 - seeded statistical sampling, not crypto
    needed: dict[int, int | None] = {}
    rule = (p_threshold, max_drop)
    critical = sorted(_critical_drop(rng, n, discordance, needed, rule) for _ in range(draws))
    # Round first so float noise (0.7 * 10 == 7.000000000000001) cannot shift the index.
    return critical[math.ceil(round(power * draws, 9)) - 1]


def observed_detectable_drop(
    n: int,
    discordant: int,
    *,
    power: float = 0.8,
    seed: int = 0,
    p_threshold: float = 0.95,
    max_drop: float = 0.0,
) -> float | None:
    """``detectable_drop`` for a suite that saw ``discordant`` disagreeing units of ``n``.

    The disagreement rate is estimated as ``(discordant + 1) / (n + 2)``, never 0, so
    two identical runs do not claim that a drop of any size would be caught. None when
    no drop is detectable.
    """
    if n < 1 or not 0 <= discordant <= n:
        raise ValueError("observed_detectable_drop: need 0 <= discordant <= n and n >= 1")
    discordance = (discordant + 1) / (n + 2)
    if max_drop >= 1.0:
        return None
    drop = detectable_drop(
        n, discordance, power=power, seed=seed, p_threshold=p_threshold, max_drop=max_drop
    )
    return drop if math.isfinite(drop) else None


def diffs_detectable_drop(
    diffs: list[float], *, power: float = 0.8, p_threshold: float = 0.95, max_drop: float = 0.0
) -> float | None:
    """``detectable_drop_graded`` on a suite's own spread of paired differences.

    None with fewer than two differences or zero spread (zero spread says nothing about
    how noisy a real change would be), or when no drop is detectable. The formula is
    linear in ``sd`` and ``max_drop`` together and takes a tolerance below 1, so both
    are divided by a common scale first and the result multiplied back, which keeps it
    valid for latency in milliseconds.
    """
    n = len(diffs)
    if n < 2:
        return None
    mean = math.fsum(diffs) / n
    sd = math.sqrt(math.fsum((d - mean) ** 2 for d in diffs) / (n - 1))
    if sd / math.sqrt(n) == 0.0:
        return None
    scale = max(1.0, 2.0 * max_drop)
    drop = detectable_drop_graded(
        n, sd / scale, power=power, p_threshold=p_threshold, max_drop=max_drop / scale
    )
    return drop * scale if math.isfinite(drop) else None


def detectable_drop_graded(
    n: int,
    sd: float,
    *,
    power: float = 0.8,
    p_threshold: float = 0.95,
    max_drop: float = 0.0,
) -> float:
    """Smallest true mean drop a graded metric over ``n`` paired units would fail on.

    ``sd`` is the standard deviation of the per-unit differences. From the paired-t
    power formula with ``se = sd / sqrt(n)`` and ``df = n - 1``: the test part of the
    rule needs the mean below ``-t_{p_threshold, df} * se`` and the tolerance part needs
    it below ``-max_drop``, so the drop flagged with probability ``power`` is
    ``max(t_{p_threshold, df} * se, max_drop) + t_{power, df} * se``. The sign-flip test
    that ``paired_graded`` uses has about the power of the t-test for near-normal,
    mostly non-zero differences, and the simulation tests check the formula against it
    at n = 30. The formula is approximate and slightly optimistic: it uses central t
    quantiles, treats the two conditions as one threshold (when they are close, both
    holding is a little rarer), and ignores how coarse the sign-flip p-value is at
    small ``n`` or when many differences are exactly 0 (its largest ``p_worse`` is
    ``1 - 2**-m`` for ``m`` non-zero differences).

    Returns ``math.inf`` when undefined: ``n < 2`` (no degrees of freedom), or when even
    an all-negative suite cannot reach ``p_threshold`` because the sign-flip test's
    largest ``p_worse`` is ``1 - 2**-n``. ``sd == 0`` returns ``max_drop``.
    """
    name = "detectable_drop_graded"
    if not (math.isfinite(sd) and sd >= 0.0):
        raise ValueError(f"{name}: sd must be finite and non-negative")
    _check_common(name, power, p_threshold, max_drop)
    if n < 2 or 2.0**-n > 1.0 - p_threshold:
        return math.inf
    se = sd / math.sqrt(n)
    if se == 0.0:
        return max_drop
    df = n - 1
    return max(t_ppf(p_threshold, df) * se, max_drop) + t_ppf(power, df) * se
