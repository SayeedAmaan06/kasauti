"""Seeded draws of paired pass-or-fail tables, identical on every platform.

A paired table is ``(n10, n01)``: units that only base passes and units that only head
passes. The four gate rules studied here read nothing else (the concordant units enter
only through ``n``), so the base pass rate does not need to be simulated.

Binomials are drawn by inversion against an exact cumulative table built with
``fractions.Fraction`` and rounded once to float. Only ``random.random`` (Mersenne
Twister, the same on every platform) and float comparisons touch the stream, so a seed
gives the same tables on Windows, macOS and Linux. The decisions read off those tables
go through ``math.lgamma``, ``exp``, ``log`` and ``random.gammavariate``, whose last bits
can differ between C libraries; a decision flips only if a value sits within about 1e-15
of a threshold, so results match across platforms in practice, not by proof.
"""

from __future__ import annotations

import bisect
import hashlib
import random
from fractions import Fraction

Table = tuple[int, int]  # (n10, n01)

_CDF_CACHE: dict[tuple[int, Fraction], list[float]] = {}


def cell_seed(master: int, key: str) -> int:
    """A per-cell seed derived from the master seed, independent of worker count."""
    digest = hashlib.sha256(f"{master}:{key}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _cdf(n: int, p: Fraction) -> list[float]:
    """Cumulative binomial probabilities ``P(X <= k)`` for ``k = 0..n``, exact then rounded."""
    key = (n, p)
    cached = _CDF_CACHE.get(key)
    if cached is not None:
        return cached
    q = 1 - p
    pmf = q**n
    total = Fraction(0)
    out: list[float] = []
    for k in range(n + 1):
        total += pmf
        out.append(float(total))
        if k < n:
            pmf = pmf * (n - k) * p / ((k + 1) * q)
    out[-1] = 1.0
    _CDF_CACHE[key] = out
    return out


def binomial(rng: random.Random, n: int, p: Fraction) -> int:
    """One Binomial(``n``, ``p``) draw from one uniform."""
    if not 0 <= p <= 1:
        raise ValueError("binomial: p must lie in [0, 1]")
    if n <= 0 or p == 0:
        return 0
    if p == 1:
        return n
    return bisect.bisect_right(_cdf(n, p), rng.random())


def multinomial_table(rng: random.Random, n: int, p10: Fraction, p01: Fraction) -> Table:
    """``(n10, n01)`` for ``n`` units with base-only rate ``p10`` and head-only rate ``p01``."""
    if p10 < 0 or p01 < 0 or p10 + p01 > 1:
        raise ValueError("multinomial_table: need p10, p01 >= 0 and p10 + p01 <= 1")
    n01 = binomial(rng, n, p01)
    rest = 1 - p01
    n10 = binomial(rng, n - n01, p10 / rest) if rest > 0 else 0
    return n10, n01


def cell_rates(discordance: Fraction, drop: Fraction) -> tuple[Fraction, Fraction]:
    """``(p10, p01)``: no-change discordance split evenly, the drop added to base-only."""
    half = discordance / 2
    return half + drop, half


def correlated_family(
    rng: random.Random,
    n: int,
    m: int,
    rates: tuple[Fraction, Fraction],
    share: Fraction,
) -> tuple[Table, ...]:
    """``m`` metric tables over the same ``n`` cases with shared per-case difficulty.

    Each case draws one shared outcome (base-only, head-only or concordant). For each
    metric, each case independently takes the shared outcome with probability ``share``
    and a fresh outcome otherwise, so every metric's table is marginally multinomial with
    the given ``rates`` while hard cases tend to flip on several metrics together.
    ``share = 0`` gives independent metrics.
    """
    p10, p01 = rates
    if share == 0:
        return tuple(multinomial_table(rng, n, p10, p01) for _ in range(m))
    a10, a01 = multinomial_table(rng, n, p10, p01)
    acc = n - a10 - a01
    tables: list[Table] = []
    for _ in range(m):
        k10, k01 = binomial(rng, a10, share), binomial(rng, a01, share)
        kcc = binomial(rng, acc, share)
        f10, f01 = multinomial_table(rng, n - k10 - k01 - kcc, p10, p01)
        tables.append((k10 + f10, k01 + f01))
    return tuple(tables)
