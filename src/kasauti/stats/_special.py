"""Special functions in pure Python: regularised incomplete beta and Student-t.

Private to ``kasauti.stats``. No numpy or scipy: the harness has five runtime
dependencies and none of them is a numerics library.
"""

from __future__ import annotations

import math

_MAX_ITER = 500
_EPS = 1e-15
_TINY = 1e-300
_PPF_TOL = 1e-12


def _nonzero(value: float) -> float:
    return value if abs(value) > _TINY else _TINY


def _lentz_step(coef: float, c: float, d: float) -> tuple[float, float, float]:
    """One modified-Lentz update; returns the new ``c``, ``d`` and their product."""
    d = 1.0 / _nonzero(1.0 + coef * d)
    c = _nonzero(1.0 + coef / c)
    return c, d, c * d


def _beta_cf(x: float, a: float, b: float) -> float:
    """Continued fraction for the incomplete beta (Numerical Recipes ``betacf``)."""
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
    raise ArithmeticError("incomplete beta continued fraction did not converge")


def betainc(x: float, a: float, b: float) -> float:
    """Regularised incomplete beta function ``I_x(a, b)``."""
    if not 0.0 <= x <= 1.0:
        raise ValueError("betainc: x must lie in [0, 1]")
    if not (a > 0.0 and b > 0.0):
        raise ValueError("betainc: a and b must be positive")
    if x in (0.0, 1.0):
        return x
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


def t_ppf(p: float, df: float) -> float:
    """Quantile of Student's t: the ``t`` with ``t_cdf(t, df) == p``, by bisection."""
    if not 0.0 < p < 1.0:
        raise ValueError("t_ppf: p must lie strictly between 0 and 1")
    if not df > 0.0:
        raise ValueError("t_ppf: df must be positive")
    if p == 0.5:
        return 0.0
    if p < 0.5:
        return -t_ppf(1.0 - p, df)
    low, high = 0.0, 1.0
    while t_cdf(high, df) < p:
        low, high = high, high * 2.0
    while high - low > _PPF_TOL * max(1.0, high):
        mid = 0.5 * (low + high)
        if t_cdf(mid, df) < p:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)
