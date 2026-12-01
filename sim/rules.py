"""The three comparison rules the shipped gate is measured against.

Every rule sees one paired table ``(n10, n01)`` over ``n`` units. The per-unit difference
head minus base is ``-1`` on ``n10`` units, ``+1`` on ``n01`` units and ``0`` elsewhere,
so its mean is ``(n01 - n10) / n``. Each rule blocks on the same two-part shape as the
shipped gate, so only the evidence measure differs:

1. ``fixed``: block when the mean difference is below ``-max_drop``. No evidence check.
2. ``clt``: also require ``Phi(-mean / se) >= p_threshold``, the normal approximation.
3. ``bootstrap``: also require ``P*(mean* < 0) >= p_threshold`` under the paired
   bootstrap, computed exactly (the limit of infinitely many resamples), so it carries
   no resampling noise.
"""

from __future__ import annotations

import functools
import math
from statistics import NormalDist

_NORMAL = NormalDist()
# Binomial terms below exp(-45) (about 3e-20) are dropped from the exact bootstrap sum.
_LOG_NEGLIGIBLE = -45.0


def mean_diff(n: int, n10: int, n01: int) -> float:
    """Head minus base, averaged over the ``n`` units."""
    _check(n, n10, n01)
    return (n01 - n10) / n


def fixed_blocks(n: int, n10: int, n01: int, max_drop: float) -> bool:
    """Rule 1: the difference of two averages is beyond the tolerance."""
    return mean_diff(n, n10, n01) < -max_drop


def clt_p_worse(n: int, n10: int, n01: int) -> float:
    """``Phi(-mean / se)`` with the sample standard error of the paired differences.

    No discordant unit gives no evidence (0.0). When every unit moved the same way the
    spread is zero and the evidence is certain: 1.0 for a drop, 0.0 for a rise.
    """
    mean = mean_diff(n, n10, n01)
    if n10 + n01 == 0:
        return 0.0
    if n < 2:
        return 1.0 if mean < 0 else 0.0
    var = ((n10 + n01) - n * mean * mean) / (n - 1)
    if var <= 0.0:
        return 1.0 if mean < 0 else 0.0
    return _NORMAL.cdf(-mean / math.sqrt(var / n))


def clt_blocks(n: int, n10: int, n01: int, max_drop: float, p_threshold: float) -> bool:
    """Rule 2: beyond the tolerance and the normal-approximation evidence is strong."""
    return fixed_blocks(n, n10, n01, max_drop) and clt_p_worse(n, n10, n01) >= p_threshold


def _log_pmf(k: int, n: int, log_p: float, log_q: float) -> float:
    return (
        math.lgamma(n + 1)
        - math.lgamma(k + 1)
        - math.lgamma(n - k + 1)
        + k * log_p
        + (n - k) * log_q
    )


def _upper_half(k: int, r: float) -> float:
    """``P(Bin(k, r) > k / 2)`` for ``0 < r < 1``."""
    log_r, log_s = math.log(r), math.log1p(-r)
    total = 0.0
    for j in range(k // 2 + 1, k + 1):
        lp = _log_pmf(j, k, log_r, log_s)
        if lp > _LOG_NEGLIGIBLE:
            total += math.exp(lp)
    return total


@functools.lru_cache(maxsize=200_000)
def bootstrap_p_worse(n: int, n10: int, n01: int) -> float:
    """``P*(mean* < 0)`` when the ``n`` pairs are resampled with replacement.

    A resample is Multinomial(n; n10/n, n01/n, rest/n). Its discordant count ``K*`` is
    Binomial(n, (n10 + n01) / n), and given ``K* = k`` its base-only count is
    Binomial(k, n10 / (n10 + n01)); the resampled mean is negative when base-only units
    are more than half of the ``k``. Summing over ``k`` gives the exact probability.
    """
    _check(n, n10, n01)
    disc = n10 + n01
    if disc == 0 or n10 == 0:
        return 0.0
    q = disc / n
    if n01 == 0:
        return 1.0 if q == 1.0 else -math.expm1(n * math.log1p(-q))
    r = n10 / disc
    if q == 1.0:
        return _upper_half(n, r)
    log_q, log_nq = math.log(q), math.log1p(-q)
    total = 0.0
    for k in range(1, n + 1):
        lp = _log_pmf(k, n, log_q, log_nq)
        if lp > _LOG_NEGLIGIBLE:
            total += math.exp(lp) * _upper_half(k, r)
    return min(1.0, total)


def bootstrap_blocks(n: int, n10: int, n01: int, max_drop: float, p_threshold: float) -> bool:
    """Rule 3: beyond the tolerance and the bootstrap evidence is strong."""
    if not fixed_blocks(n, n10, n01, max_drop):
        return False
    return bootstrap_p_worse(n, n10, n01) >= p_threshold


def _check(n: int, n10: int, n01: int) -> None:
    if n < 1 or n10 < 0 or n01 < 0 or n10 + n01 > n:
        raise ValueError("need n >= 1 and 0 <= n10, n01 with n10 + n01 <= n")
