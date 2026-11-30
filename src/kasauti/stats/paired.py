"""Paired comparisons of a base run against a head run, case by case."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from kasauti.stats._special import t_cdf, t_ppf

# Jeffreys-style Dirichlet prior weight on each of the four paired cells.
PRIOR = 0.5


@dataclass(frozen=True)
class Paired:
    """A paired change, head minus base.

    ``delta`` is the point estimate, ``low`` and ``high`` bound the interval at the
    requested level, and ``p_worse`` is the probability that head is below base.
    """

    delta: float
    low: float
    high: float
    p_worse: float


def _check_level(level: float, name: str) -> None:
    if not 0.0 < level < 1.0:
        raise ValueError(f"{name}: level must lie strictly between 0 and 1")


def _point_mass(point: float) -> Paired:
    p_worse = 1.0 if point < 0.0 else 0.5 if point == 0.0 else 0.0
    return Paired(delta=point, low=point, high=point, p_worse=p_worse)


def _unbounded(point: float) -> Paired:
    return Paired(delta=point, low=-math.inf, high=math.inf, p_worse=0.5)


def _quantile(ordered: list[float], q: float) -> float:
    """Linear-interpolation quantile of an already sorted, non-empty list."""
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def paired_binary(
    n11: int,
    n10: int,
    n01: int,
    n00: int,
    *,
    draws: int = 20000,
    seed: int = 0,
    level: float = 0.95,
) -> Paired:
    """Bayesian paired comparison of two pass-or-fail runs over the same cases.

    The counts are: both pass (``n11``), only base passes (``n10``), only head passes
    (``n01``) and both fail (``n00``). They get a Dirichlet(1/2, 1/2, 1/2, 1/2) prior,
    following Bowyer et al., ICML 2025 (arXiv 2503.01747), who show Bayesian intervals
    keep their coverage on small eval suites where CLT intervals do not. Pairing by case
    follows Miller 2024 (arXiv 2411.00640).

    The posterior is sampled ``draws`` times with ``random.Random(seed).gammavariate``.
    ``n11`` and ``n00`` enter only through their sum, so they share one gamma variate
    (a sum of independent gammas with a common scale is a gamma). ``delta`` is the
    posterior median of ``p01 - p10``, ``low``/``high`` the equal-tailed interval and
    ``p_worse`` the share of draws with head below base. Same seed, same result.
    """
    if min(n11, n10, n01, n00) < 0:
        raise ValueError("paired_binary: counts must be non-negative")
    if draws < 1:
        raise ValueError("paired_binary: draws must be at least 1")
    _check_level(level, "paired_binary")
    deltas = _sample_deltas(n11 + n00, n10, n01, draws, seed)
    tail = (1.0 - level) / 2.0
    return Paired(
        delta=_quantile(deltas, 0.5),
        low=_quantile(deltas, tail),
        high=_quantile(deltas, 1.0 - tail),
        p_worse=sum(d < 0.0 for d in deltas) / draws,
    )


def _sample_deltas(concordant: int, n10: int, n01: int, draws: int, seed: int) -> list[float]:
    """Sorted posterior draws of ``p01 - p10`` under the Dirichlet(1/2, ...) prior."""
    rng = random.Random(seed)  # noqa: S311 - seeded statistical sampling, not crypto
    gamma = rng.gammavariate
    shape10, shape01 = n10 + PRIOR, n01 + PRIOR
    shape_rest = concordant + 2 * PRIOR
    deltas: list[float] = []
    for _ in range(draws):
        g10 = gamma(shape10, 1.0)
        g01 = gamma(shape01, 1.0)
        deltas.append((g01 - g10) / (g10 + g01 + gamma(shape_rest, 1.0)))
    deltas.sort()
    return deltas


def paired_graded(diffs: list[float], level: float = 0.95) -> Paired:
    """Paired Student-t comparison on per-unit head-minus-base differences.

    Follows Miller 2024 (arXiv 2411.00640): compare two systems on paired per-question
    differences, with a t interval for the mean difference. ``p_worse`` is the one-sided
    ``P(true mean difference < 0)`` read from the t posterior of the mean under a flat
    prior. It is one minus the one-sided p-value for "head is no worse" (H0: mean >= 0),
    so the gate's ``p = 1 - p_worse`` is that p-value.

    Edge cases, handled explicitly:

    - empty ``diffs`` raises ``ValueError``: there is nothing to compare;
    - one unit gives ``delta`` equal to that difference, an unbounded interval
      ``(-inf, inf)`` and ``p_worse = 0.5``: no variance can be estimated;
    - zero variance (every difference equal, or a spread so small its standard error
      underflows to 0) is a point mass at the mean ``c``: ``low = high = c`` and
      ``p_worse`` is 1.0, 0.5 or 0.0 as ``c`` is below, at or above zero.

    Non-finite differences, and differences so large their squares overflow, raise
    ``ValueError``.
    """
    _check_level(level, "paired_graded")
    if not diffs:
        raise ValueError("paired_graded: diffs must not be empty")
    if not all(math.isfinite(d) for d in diffs):
        raise ValueError("paired_graded: diffs must be finite")
    n = len(diffs)
    if all(d == diffs[0] for d in diffs):
        return _point_mass(diffs[0]) if n > 1 else _unbounded(diffs[0])
    try:
        mean = math.fsum(diffs) / n
        var = math.fsum((d - mean) ** 2 for d in diffs) / (n - 1)
    except OverflowError as exc:
        raise ValueError("paired_graded: diffs too large to square") from exc
    se = math.sqrt(var / n)
    if se == 0.0:
        return _point_mass(mean)
    df = n - 1
    half = t_ppf(0.5 + level / 2.0, df) * se
    return Paired(
        delta=mean,
        low=mean - half,
        high=mean + half,
        p_worse=t_cdf(-mean / se, df),
    )
