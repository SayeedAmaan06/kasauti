"""Paired comparisons of a base run against a head run, case by case."""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, replace

from kasauti.stats._signflip import sign_flip_p_value
from kasauti.stats._special import betainc, t_ppf

# Jeffreys-style Dirichlet prior weight on each of the four paired cells.
PRIOR = 0.5


@dataclass(frozen=True)
class Paired:
    """A paired change, head minus base.

    ``delta`` is the point estimate and ``low`` and ``high`` bound the interval at the
    requested level. ``p_worse`` is the evidence that head is below base: a posterior
    probability for ``paired_binary``, and one minus a one-sided permutation p-value for
    ``paired_graded``. In both, the gate reads ``1 - p_worse`` as a p-value. The gate
    reports ``paired_change``'s ``delta`` (the raw mean difference); ``paired_binary``'s
    own ``delta`` is the posterior median, which is shrunk toward zero.
    """

    delta: float
    low: float
    high: float
    p_worse: float


def _check_level(level: float, name: str) -> None:
    if not 0.0 < level < 1.0:
        raise ValueError(f"{name}: level must lie strictly between 0 and 1")


def _quantile(ordered: list[float], q: float) -> float:
    """Linear-interpolation quantile of an already sorted, non-empty list."""
    pos = q * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def binary_p_worse(n10: int, n01: int) -> float:
    """``P(p01 < p10)`` under the Dirichlet(1/2, 1/2, 1/2, 1/2) posterior, in closed form.

    Given the counts, ``p01 / (p01 + p10)`` is Beta(n01 + 1/2, n10 + 1/2), so the
    probability that head is below base is ``I_{1/2}(n01 + 1/2, n10 + 1/2)``.
    """
    return betainc(0.5, n01 + PRIOR, n10 + PRIOR)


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

    ``p_worse`` is exact: ``I_{1/2}(n01 + 1/2, n10 + 1/2)`` (see ``binary_p_worse``), so the
    ``p_worse >= p_threshold`` half of the drop rule never depends on the seed or on
    ``draws``. ``delta`` is still a Monte Carlo median, so the ``delta < -max_drop`` half
    can vary with the seed when ``delta`` sits within sampling noise of the tolerance.

    ``delta``, ``low`` and ``high`` come from ``draws`` posterior samples drawn with
    ``random.Random(seed).gammavariate``. ``n11`` and ``n00`` enter only through their
    sum, so they share one gamma variate (a sum of independent gammas with a common
    scale is a gamma). ``delta`` is the posterior median of ``p01 - p10`` and
    ``low``/``high`` the equal-tailed interval. Because ``p_worse = P(delta < 0)`` is
    exact, an endpoint is moved to 0 when sampling noise alone put 0 outside an
    interval that the exact tail says contains it (``tail < p_worse < 1 - tail``);
    without this, tables at the edge were excluded on about half of all seeds and null
    coverage at n = 300 fell to 0.933. Same seed, same result.
    """
    if min(n11, n10, n01, n00) < 0:
        raise ValueError("paired_binary: counts must be non-negative")
    if draws < 1:
        raise ValueError("paired_binary: draws must be at least 1")
    _check_level(level, "paired_binary")
    deltas = _sample_deltas(n11 + n00, n10, n01, draws, seed)
    tail = (1.0 - level) / 2.0
    p_worse = binary_p_worse(n10, n01)
    low, high = _quantile(deltas, tail), _quantile(deltas, 1.0 - tail)
    # p_worse is P(delta < 0) exactly, so it says on which side of 0 each true endpoint
    # lies. Where it puts 0 inside the interval, do not let sampling noise push it out.
    if p_worse < 1.0 - tail:
        high = max(high, 0.0)
    if p_worse > tail:
        low = min(low, 0.0)
    return Paired(delta=_quantile(deltas, 0.5), low=low, high=high, p_worse=p_worse)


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


def _t_interval(diffs: list[float], level: float) -> tuple[float, float, float]:
    """Mean and Student-t interval; a point mass when the spread is zero or underflows."""
    n = len(diffs)
    if all(d == diffs[0] for d in diffs):
        point = diffs[0]
        return (point, -math.inf, math.inf) if n == 1 else (point, point, point)
    try:
        mean = math.fsum(diffs) / n
        var = math.fsum((d - mean) ** 2 for d in diffs) / (n - 1)
    except OverflowError as exc:
        raise ValueError("paired_graded: diffs too large to square") from exc
    se = math.sqrt(var / n)
    if se == 0.0:
        return mean, mean, mean
    half = t_ppf(0.5 + level / 2.0, n - 1) * se
    return mean, mean - half, mean + half


def paired_graded(
    diffs: list[float], level: float = 0.95, *, seed: int = 0, flips: int = 10000
) -> Paired:
    """Paired comparison on per-unit head-minus-base differences.

    ``p_worse`` comes from a sign-flip permutation test of "nothing changed" against the
    one-sided alternative "mean difference below 0": ``p_worse = 1 - p``. When nothing
    changed, head and base are exchangeable within each unit, so every difference is
    symmetric about zero and each sign pattern is equally likely. The test is exact for
    that null (head and base exchangeable) whatever the shape of the differences:
    skewed, heavy-tailed or sparse, its false-block rate at ``p_worse >= 1 - alpha`` is
    at most ``alpha``. It is not a test of "mean difference is 0": differences that are
    skewed with mean 0 are a real change of distribution, and the test flags them when
    most units moved down. Zero differences have no sign to flip
    and are left out of the permutation (they add 0 to every flipped sum). With 16 or
    fewer non-zero differences every sign pattern is enumerated; otherwise ``flips``
    seeded random patterns are drawn with ``random.Random(seed)`` and ``p`` uses the
    add-one estimator ``(1 + hits) / (flips + 1)``, which keeps the test exact and never
    reports ``p = 0``, so Monte Carlo ``p_worse`` is never 1.0. No sign pattern can be
    more extreme than all differences negative, so ``p_worse <= 1 - 2**-m`` for ``m``
    non-zero differences: the test is not sure of a drop seen on three units.

    ``delta`` is the mean difference and ``low``/``high`` a Student-t interval for it,
    following Miller 2024 (arXiv 2411.00640). The interval is approximate: it assumes
    near-normal means and can under-cover for skewed differences on small suites.

    Edge cases, handled explicitly:

    - empty ``diffs`` raises ``ValueError``: there is nothing to compare;
    - one unit gives an unbounded interval ``(-inf, inf)`` and ``p_worse`` of 0.5 for a
      negative difference (one of two sign patterns is at least as low), else 0.0;
    - zero spread (every difference equal, or a spread so small its standard error
      underflows to 0) gives the point interval ``low = high = mean``;
    - every difference zero gives ``p = 1`` and ``p_worse = 0.0``: no evidence of a drop.

    Non-finite differences, differences so large their squares overflow, and
    ``flips < 1`` raise ``ValueError``.
    """
    _check_level(level, "paired_graded")
    if not diffs:
        raise ValueError("paired_graded: diffs must not be empty")
    if not all(math.isfinite(d) for d in diffs):
        raise ValueError("paired_graded: diffs must be finite")
    if flips < 1:
        raise ValueError("paired_graded: flips must be at least 1")
    mean, low, high = _t_interval(diffs, level)
    p_value = sign_flip_p_value(diffs, random.Random(seed), flips)  # noqa: S311
    return Paired(delta=mean, low=low, high=high, p_worse=1.0 - p_value)


def binary_counts(base: Sequence[float], head: Sequence[float]) -> tuple[int, int, int, int]:
    """``(n11, n10, n01, n00)`` of paired pass-or-fail values (1.0 pass, 0.0 fail)."""
    pairs = list(zip(base, head, strict=True))
    n11 = sum(b == 1.0 and h == 1.0 for b, h in pairs)
    n10 = sum(b == 1.0 and h == 0.0 for b, h in pairs)
    n01 = sum(b == 0.0 and h == 1.0 for b, h in pairs)
    return n11, n10, n01, len(pairs) - n11 - n10 - n01


def paired_change(
    base: Sequence[float],
    head: Sequence[float],
    *,
    binary: bool,
    lower_is_better: bool = False,
    draws: int = 20000,
    seed: int = 0,
    level: float = 0.95,
) -> Paired:
    """The paired comparison the gate reads, over non-empty matching unit values.

    ``delta`` is the raw mean difference, head minus base, for binary and graded alike.
    Binary values keep ``paired_binary``'s posterior interval and exact ``p_worse``.
    Graded values use ``paired_graded``. When lower is better (cost, latency) a rise is
    worse, so the differences are negated before the test and its lower tail is read
    directly, never flipped afterwards: identical runs give ``p_worse`` 0.0 in both
    directions. The interval is negated back to head minus base.
    """
    if not base:
        raise ValueError("paired_change: needs at least one unit")
    diffs = [h - b for b, h in zip(base, head, strict=True)]
    raw = math.fsum(diffs) / len(diffs)
    if binary:
        stats = paired_binary(*binary_counts(base, head), draws=draws, seed=seed, level=level)
        return replace(stats, delta=raw)
    if lower_is_better:
        rise = paired_graded([-d for d in diffs], level=level, seed=seed)
        return Paired(delta=raw, low=-rise.high, high=-rise.low, p_worse=rise.p_worse)
    return replace(paired_graded(diffs, level=level, seed=seed), delta=raw)
