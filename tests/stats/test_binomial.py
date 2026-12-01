"""The exact binomial sampler that ``detectable_drop`` uses in place of a Bernoulli loop."""

from __future__ import annotations

import math
import random

import pytest

from kasauti.stats._binomial import binomial_variate


def _pmf(n: int, p: float, k: int) -> float:
    return math.comb(n, k) * p**k * (1.0 - p) ** (n - k)


class _GridRng(random.Random):
    """Returns ``(i + 0.5) / size`` for i = 0, 1, ...: every uniform on an even grid."""

    def __init__(self, size: int) -> None:
        super().__init__(0)
        self._size = size
        self._i = 0

    def random(self) -> float:
        value = (self._i + 0.5) / self._size
        self._i += 1
        return value


@pytest.mark.parametrize(("n", "p"), [(1, 0.3), (5, 0.3), (12, 0.05), (20, 0.5), (30, 0.93)])
def test_exact_enumeration_matches_the_binomial_pmf(n: int, p: float) -> None:
    # Feeding every uniform on a fine grid makes the sampler's mass for each k exact up
    # to the grid step, so this checks it is an exact inversion, not an approximation.
    size = 200_000
    rng = _GridRng(size)
    counts = [0] * (n + 1)
    for _ in range(size):
        counts[binomial_variate(rng, n, p)] += 1
    for k in range(n + 1):
        assert abs(counts[k] / size - _pmf(n, p, k)) <= 2.0 / size, k


def _naive(rng: random.Random, n: int, p: float) -> int:
    return sum(rng.random() < p for _ in range(n))


def _chi_square(counts: list[int], probs: list[float], draws: int) -> tuple[float, int]:
    """Pearson statistic and degrees of freedom, pooling cells expected below 5."""
    stat, cells, pooled_obs, pooled_exp = 0.0, 0, 0, 0.0
    for observed, prob in zip(counts, probs, strict=True):
        pooled_obs += observed
        pooled_exp += prob * draws
        if pooled_exp >= 5.0:
            stat += (pooled_obs - pooled_exp) ** 2 / pooled_exp
            cells += 1
            pooled_obs, pooled_exp = 0, 0.0
    if pooled_exp > 0.0:
        stat += (pooled_obs - pooled_exp) ** 2 / pooled_exp
        cells += 1
    return stat, cells - 1


@pytest.mark.parametrize(("n", "p"), [(40, 0.05), (300, 0.1), (2_000, 0.5)])
def test_seeded_samples_match_the_naive_loop_by_chi_square(n: int, p: float) -> None:
    draws = 4_000
    probs = [_pmf(n, p, k) if n <= 300 else math.nan for k in range(n + 1)]
    fast_rng, naive_rng = random.Random(11), random.Random(12)
    fast = [0] * (n + 1)
    naive = [0] * (n + 1)
    for _ in range(draws):
        fast[binomial_variate(fast_rng, n, p)] += 1
        naive[_naive(naive_rng, n, p)] += 1
    if n <= 300:
        for counts in (fast, naive):
            stat, df = _chi_square(counts, probs, draws)
            # Mean df, sd sqrt(2 df): six sds is far beyond any seeded fluke.
            assert stat < df + 6.0 * math.sqrt(2.0 * df), (stat, df)
    mean_fast = sum(k * c for k, c in enumerate(fast)) / draws
    mean_naive = sum(k * c for k, c in enumerate(naive)) / draws
    se = math.sqrt(2.0 * n * p * (1.0 - p) / draws)
    assert abs(mean_fast - mean_naive) < 6.0 * se


def test_large_n_mean_and_variance_are_right() -> None:
    n, p, draws = 10_000, 0.05, 4_000
    rng = random.Random(3)
    values = [binomial_variate(rng, n, p) for _ in range(draws)]
    mean = sum(values) / draws
    var = sum((v - mean) ** 2 for v in values) / (draws - 1)
    assert abs(mean - n * p) < 6.0 * math.sqrt(n * p * (1 - p) / draws)
    assert 0.85 < var / (n * p * (1 - p)) < 1.15


def test_same_seed_same_values_and_one_uniform_per_draw() -> None:
    first = [binomial_variate(random.Random(5), 10_000, 0.05) for _ in range(3)]
    rng_a, rng_b = random.Random(5), random.Random(5)
    seq = [binomial_variate(rng_a, 10_000, 0.05) for _ in range(50)]
    assert seq == [binomial_variate(rng_b, 10_000, 0.05) for _ in range(50)]
    assert len(set(first)) == 1
    calls = random.Random(9)
    binomial_variate(calls, 500, 0.2)
    reference = random.Random(9)
    reference.random()
    assert calls.random() == reference.random()


def test_pinned_values_do_not_drift() -> None:
    # Pinned so a change to the sampler, which would move seeded power numbers, is seen.
    rng = random.Random(2024)
    assert [binomial_variate(rng, 10_000, 0.05) for _ in range(5)] == PINNED


def test_edge_probabilities_and_sizes() -> None:
    rng = random.Random(0)
    assert binomial_variate(rng, 10, 0.0) == 0
    assert binomial_variate(rng, 10, 1.0) == 10
    assert binomial_variate(rng, 0, 0.4) == 0
    assert all(0 <= binomial_variate(rng, 3, 0.999) <= 3 for _ in range(100))
    with pytest.raises(ValueError, match="binomial_variate"):
        binomial_variate(rng, -1, 0.5)
    with pytest.raises(ValueError, match="binomial_variate"):
        binomial_variate(rng, 5, 1.5)


PINNED = [514, 524, 509, 535, 512]


class _CountingRandom(random.Random):
    calls = 0

    def random(self) -> float:
        _CountingRandom.calls += 1
        return super().random()


def test_detectable_drop_draws_a_handful_of_uniforms_per_suite_not_n(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from kasauti.stats import power

    monkeypatch.setattr(power.random, "Random", _CountingRandom)
    _CountingRandom.calls = 0
    draws = 200
    power.detectable_drop(10_000, 0.1, draws=draws)
    # One uniform for the binomial count plus the Beta draw's few; the old loop used n.
    assert 0 < _CountingRandom.calls <= 20 * draws
