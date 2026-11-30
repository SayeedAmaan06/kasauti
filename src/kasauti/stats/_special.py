"""Special functions in pure Python: regularised incomplete beta and Student-t.

Private to ``kasauti.stats``. No numpy or scipy: the harness has five runtime
dependencies and none of them is a numerics library.
"""

from __future__ import annotations

import functools
import logging
import math
from statistics import NormalDist

_LOG = logging.getLogger("kasauti.stats.special")

# The continued fraction needs O(sqrt(max(a, b))) terms; this cap covers a and b up to
# about 1e7, far past any suite size, so it is a backstop, not a limit hit in normal use.
_MAX_ITER = 20000
_EPS = 1e-14
_TINY = 1e-300
_PPF_TOL = 1e-12
_NEWTON_STEPS = 60
_NORMAL = NormalDist()


def _nonzero(value: float) -> float:
    return value if abs(value) > _TINY else _TINY


def _lentz_step(coef: float, c: float, d: float) -> tuple[float, float, float]:
    """One modified-Lentz update; returns the new ``c``, ``d`` and their product."""
    d = 1.0 / _nonzero(1.0 + coef * d)
    c = _nonzero(1.0 + coef / c)
    return c, d, c * d


def _beta_cf(x: float, a: float, b: float) -> float:
    """Continued fraction for the incomplete beta (Numerical Recipes ``betacf``).

    Never raises: if the cap is reached the current estimate is returned and a warning
    is logged, because a caller deciding a gate must not see ``ArithmeticError``.
    """
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 / _nonzero(1.0 - qab * x / qap)
    h = d
    for m in range(1, _MAX_ITER + 1):
        m2 = 2 * m
        even = m * (b - m) * x / ((qam + m2) * (a + m2))
        c, d, factor = _lentz_step(even, c, d)
        h *= factor
        odd = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        c, d, factor = _lentz_step(odd, c, d)
        h *= factor
        if abs(factor - 1.0) < _EPS:
            return h
    _LOG.warning(
        "incomplete beta continued fraction stopped at %d terms (a=%g, b=%g)", _MAX_ITER, a, b
    )
    return h


def betainc(x: float, a: float, b: float) -> float:
    """Regularised incomplete beta function ``I_x(a, b)``."""
    if not 0.0 <= x <= 1.0:
        raise ValueError("betainc: x must lie in [0, 1]")
    if not (a > 0.0 and b > 0.0):
        raise ValueError("betainc: a and b must be positive")
    if x in (0.0, 1.0):
        return x
    if x == 0.5 and a == b:
        return 0.5  # exact by symmetry; the series would be off in the last digits
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    front = math.exp(log_front)
    # The continued fraction converges fast only below the mean; use symmetry above it.
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_cf(x, a, b) / a
    return 1.0 - front * _beta_cf(1.0 - x, b, a) / b


def t_cdf(t: float, df: float) -> float:
    """Cumulative distribution function of Student's t with ``df`` degrees of freedom."""
    if not df > 0.0:
        raise ValueError("t_cdf: df must be positive")
    if t == 0.0:
        return 0.5
    tail = 0.5 * betainc(df / (df + t * t), df / 2.0, 0.5)
    return 1.0 - tail if t > 0.0 else tail


def _t_pdf(t: float, df: float) -> float:
    log_norm = math.lgamma((df + 1.0) / 2.0) - math.lgamma(df / 2.0) - 0.5 * math.log(df * math.pi)
    return math.exp(log_norm - (df + 1.0) / 2.0 * math.log1p(t * t / df))


def _t_start(p: float, df: float) -> float:
    """Cornish-Fisher start for the upper quantile: the normal quantile plus 1/df terms."""
    z = _NORMAL.inv_cdf(p)
    z3, z5 = z**3, z**5
    return z + (z3 + z) / (4.0 * df) + (5.0 * z5 + 16.0 * z3 + 3.0 * z) / (96.0 * df * df)


def t_ppf(p: float, df: float) -> float:
    """Quantile of Student's t: the ``t`` with ``t_cdf(t, df) == p``.

    Safeguarded Newton from a Cornish-Fisher start, falling back to bisection whenever a
    step leaves the bracket. Results are cached by ``(p, df)``, since callers ask for the
    same level and degrees of freedom over and over.
    """
    if not 0.0 < p < 1.0:
        raise ValueError("t_ppf: p must lie strictly between 0 and 1")
    if not df > 0.0:
        raise ValueError("t_ppf: df must be positive")
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -_upper_t_ppf(1.0 - p, float(df))
    return _upper_t_ppf(p, float(df))


@functools.lru_cache(maxsize=4096)
def _upper_t_ppf(p: float, df: float) -> float:
    """``t_ppf`` for ``p > 0.5``: a positive quantile."""
    guess = max(_t_start(p, df), 1e-6)
    low, high = 0.0, guess
    while t_cdf(high, df) < p:
        low, high = high, high * 2.0
    t = guess if low < guess <= high else 0.5 * (low + high)
    for _ in range(_NEWTON_STEPS):
        gap = t_cdf(t, df) - p
        if gap < 0.0:
            low = t
        else:
            high = t
        density = _t_pdf(t, df)
        step = gap / density if density > 0.0 else math.inf
        candidate = t - step
        if not low < candidate < high:
            candidate = 0.5 * (low + high)
        if abs(candidate - t) <= _PPF_TOL * max(1.0, abs(t)) or high - low <= _PPF_TOL:
            return candidate
        t = candidate
    return t
