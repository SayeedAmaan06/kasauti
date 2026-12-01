"""The sampler is exact, seeded and has the marginals the study claims."""

from __future__ import annotations

import math
import random
from fractions import Fraction

import pytest

from sim import sampling


def test_cdf_matches_the_binomial_formula() -> None:
    n, p = 30, Fraction(1, 50)
    cdf = sampling._cdf(n, p)
    running = 0.0
    for k in range(n + 1):
        running += math.comb(n, k) * (1 / 50) ** k * (49 / 50) ** (n - k)
        assert cdf[k] == pytest.approx(running, rel=1e-12)
    assert cdf[-1] == 1.0


def test_binomial_edges_and_validation() -> None:
    rng = random.Random(1)
    assert sampling.binomial(rng, 0, Fraction(1, 2)) == 0
    assert sampling.binomial(rng, 9, Fraction(0)) == 0
    assert sampling.binomial(rng, 9, Fraction(1)) == 9
    with pytest.raises(ValueError, match="p must lie"):
        sampling.binomial(rng, 9, Fraction(3, 2))
    with pytest.raises(ValueError, match="p10 \\+ p01"):
        sampling.multinomial_table(rng, 9, Fraction(3, 4), Fraction(1, 2))


def test_same_seed_same_tables() -> None:
    rates = sampling.cell_rates(Fraction(1, 10), Fraction(1, 20))
    a = [sampling.multinomial_table(random.Random(7), 100, *rates) for _ in range(3)]
    b = [sampling.multinomial_table(random.Random(7), 100, *rates) for _ in range(3)]
    assert a == b
    assert sampling.cell_seed(1, "x") == sampling.cell_seed(1, "x")
    assert sampling.cell_seed(1, "x") != sampling.cell_seed(2, "x")
    # Pinned so a change to the seed derivation cannot pass unnoticed.
    assert sampling.cell_seed(20261201, "single:30:1/25:0") == 18242447263400717263


def test_cell_rates_split_discordance_and_add_the_drop() -> None:
    assert sampling.cell_rates(Fraction(1, 10), Fraction(1, 20)) == (
        Fraction(1, 10),
        Fraction(1, 20),
    )


@pytest.mark.parametrize("share", [Fraction(0), Fraction(6, 10)])
def test_family_marginals_are_the_cell_rates(share: Fraction) -> None:
    rng = random.Random(3)
    n, reps = 100, 3000
    rates = sampling.cell_rates(Fraction(1, 5), Fraction(1, 20))  # p10 = 0.15, p01 = 0.10
    tot10 = tot01 = 0
    for _ in range(reps):
        for n10, n01 in sampling.correlated_family(rng, n, 3, rates, share):
            tot10 += n10
            tot01 += n01
    units = n * reps * 3
    # Standard error of each share is under 0.0004 here; allow about five of them.
    assert tot10 / units == pytest.approx(0.15, abs=0.002)
    assert tot01 / units == pytest.approx(0.10, abs=0.002)


def test_shared_difficulty_correlates_metrics() -> None:
    rng = random.Random(5)
    rates = sampling.cell_rates(Fraction(1, 5), Fraction(0))

    def corr(share: Fraction) -> float:
        xs, ys = [], []
        for _ in range(2000):
            (a, _), (b, _) = sampling.correlated_family(rng, 50, 2, rates, share)
            xs.append(a)
            ys.append(b)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
        vx = sum((x - mx) ** 2 for x in xs)
        vy = sum((y - my) ** 2 for y in ys)
        return cov / math.sqrt(vx * vy)

    assert abs(corr(Fraction(0))) < 0.08
    # Two metrics share a case's outcome with probability 0.36.
    assert corr(Fraction(6, 10)) == pytest.approx(0.36, abs=0.08)
