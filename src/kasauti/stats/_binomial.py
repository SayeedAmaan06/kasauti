"""An exact binomial sampler that gives the same values on every supported Python.

``random.Random.binomialvariate`` exists only from Python 3.12, and its stream differs
from anything 3.11 could do, so seeded results would depend on the interpreter. This
sampler is plain inversion: one uniform ``u`` is walked through the probability mass
function until it is used up. The walk starts at the mode and alternates outward, so it
takes about ``sqrt(n p (1 - p))`` steps instead of ``n``, and starting at the mode keeps
every visited probability far from floating-point underflow even at large ``n``.

Accuracy: the mode's mass comes from ``lgamma``, whose absolute error grows like
``n log n * 1e-16``. Up to ``n = 10**7`` (far above any suite) every mass is right to
about ``1e-8`` relative; the tests check exactness at small ``n`` and moments at 10,000.
"""

from __future__ import annotations

import math
import random


def _mode_pmf(n: int, p: float, mode: int) -> float:
    """``P(X = mode)`` for ``X ~ Binomial(n, p)``, computed in log space."""
    log_pmf = (
        math.lgamma(n + 1)
        - math.lgamma(mode + 1)
        - math.lgamma(n - mode + 1)
        + mode * math.log(p)
        + (n - mode) * math.log1p(-p)
    )
    return math.exp(log_pmf)


def binomial_variate(rng: random.Random, n: int, p: float) -> int:
    """One draw from ``Binomial(n, p)``, consuming exactly one ``rng.random()``.

    Exact inversion in a fixed visiting order (the mode, then one step up and one step
    down in turn), so the mass given to each ``k`` is its binomial probability up to
    floating-point rounding. Any rounding leftover after every value is visited, or
    after both tails underflow to zero, returns the mode.
    """
    if n < 0 or not 0.0 <= p <= 1.0:
        raise ValueError("binomial_variate: need n >= 0 and 0 <= p <= 1")
    u = rng.random()
    if n == 0 or p == 0.0:
        return 0
    if p == 1.0:
        return n
    mode = min(n, math.floor((n + 1) * p))
    odds = p / (1.0 - p)
    up = down = _mode_pmf(n, p, mode)
    hi = lo = mode
    u -= up
    while u >= 0.0:
        if hi < n and up > 0.0:
            up *= (n - hi) / (hi + 1) * odds
            hi += 1
            u -= up
            if u < 0.0:
                return hi
        if lo > 0 and down > 0.0:
            down *= lo / (n - lo + 1) / odds
            lo -= 1
            u -= down
            if u < 0.0:
                return lo
        if (hi == n or up == 0.0) and (lo == 0 or down == 0.0):
            return mode
    return mode
