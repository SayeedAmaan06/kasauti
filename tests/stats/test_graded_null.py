"""Seeded null simulations: paired_graded must not block when nothing changed.

Under "nothing changed" head and base are exchangeable, so paired differences are
symmetric about zero. These draws are symmetric but far from normal; the sign-flip test
must hold its level on them anyway.
"""

import random
from collections.abc import Callable

import pytest

from kasauti.stats.paired import paired_graded

SUITES = 2000
FLIPS = 999  # the add-one estimator keeps the test exact at any flip count
THRESHOLD = 0.95
MAX_FALSE_BLOCK = 0.06

Draw = Callable[[random.Random], float]


def _lognormal_difference(rng: random.Random) -> float:
    return rng.lognormvariate(0.0, 1.2) - rng.lognormvariate(0.0, 1.2)


def _sparse_plus_minus_one(rng: random.Random) -> float:
    u = rng.random()
    return 1.0 if u < 0.05 else -1.0 if u < 0.10 else 0.0


def _false_block_rate(draw: Draw, n: int, seed: int) -> float:
    rng = random.Random(seed)
    blocked = 0
    for suite in range(SUITES):
        diffs = [draw(rng) for _ in range(n)]
        blocked += paired_graded(diffs, seed=suite, flips=FLIPS).p_worse >= THRESHOLD
    return blocked / SUITES


@pytest.mark.parametrize("n", [20, 50, 100])
@pytest.mark.parametrize(
    "draw", [_lognormal_difference, _sparse_plus_minus_one], ids=["lognormal-diff", "sparse-pm1"]
)
def test_paired_graded_false_block_rate_is_at_most_six_percent(draw: Draw, n: int) -> None:
    assert _false_block_rate(draw, n, seed=1000 + n) <= MAX_FALSE_BLOCK


def _shifted_rate(shift: float, seed: int) -> float:
    rng = random.Random(seed)
    suites, blocked = 300, 0
    for suite in range(suites):
        diffs = [_lognormal_difference(rng) * 0.2 + shift for _ in range(50)]
        blocked += paired_graded(diffs, seed=suite, flips=FLIPS).p_worse >= THRESHOLD
    return blocked / suites


def test_paired_graded_blocks_a_real_drop_and_not_a_gain() -> None:
    # The null tests above would pass a test that never blocks, or one facing the wrong way.
    assert _shifted_rate(-0.6, seed=1) >= 0.9
    assert _shifted_rate(0.6, seed=2) <= 0.01
