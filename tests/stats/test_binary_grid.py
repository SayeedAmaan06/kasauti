"""Coverage and false-block rate of paired_binary over a grid of suite shapes.

A true drop ``x`` sets the discordant rates to ``p10 = d/2 + x`` (only base passes) and
``p01 = d/2`` (only head passes); the true change is ``p01 - p10 = -x``.

Rather than sample suites, each cell sums over every discordant table ``(n10, n01)``
weighted by its multinomial probability, so the rates carry no suite-sampling noise.
``paired_binary`` depends on ``n11`` and ``n00`` only through their sum, so the table
fixes the result. Tables below ``MIN_MASS`` are skipped and their mass counted against
the method: as not covered, and as blocked.
"""

import math
from collections.abc import Iterator

import pytest

from kasauti.stats.paired import binary_p_worse, paired_binary

DRAWS = 1000  # posterior draws per table: the interval's only remaining noise
MIN_MASS = 1e-5
# Nominal 0.95 less a margin for the test's 1000-draw intervals (production uses 20,000).
# Measured cells all sit between 0.938 and 0.9997; do not lower this to make a change pass.
MIN_COVERAGE = 0.93
MAX_FALSE_BLOCK = 0.07
THRESHOLD = 0.95
GRID_N = [30, 50, 100, 300]
GRID_DISCORDANCE = [0.02, 0.1, 0.3]


def _tables(n: int, p10: float, p01: float) -> Iterator[tuple[int, int, float]]:
    """Every ``(n10, n01, probability)`` with probability at least ``MIN_MASS``."""
    log_rest = math.log1p(-(p10 + p01))
    for n10 in range(n + 1):
        for n01 in range(n - n10 + 1):
            log_p = (
                math.lgamma(n + 1)
                - math.lgamma(n10 + 1)
                - math.lgamma(n01 + 1)
                - math.lgamma(n - n10 - n01 + 1)
                + n10 * math.log(p10)
                + n01 * math.log(p01)
                + (n - n10 - n01) * log_rest
            )
            if log_p >= math.log(MIN_MASS):
                yield n10, n01, math.exp(log_p)


def _coverage(n: int, discordance: float, drop: float) -> float:
    covered = 0.0
    for n10, n01, mass in _tables(n, discordance / 2 + drop, discordance / 2):
        result = paired_binary(n - n10 - n01, n10, n01, 0, draws=DRAWS, seed=n10 * 1000 + n01)
        covered += mass * (result.low <= -drop <= result.high)
    return covered


def _false_block_rate(n: int, discordance: float) -> float:
    kept = blocked = 0.0
    for n10, n01, mass in _tables(n, discordance / 2, discordance / 2):
        kept += mass
        blocked += mass * (binary_p_worse(n10, n01) >= THRESHOLD)
    return blocked + (1.0 - kept)


@pytest.mark.parametrize("n", GRID_N)
@pytest.mark.parametrize("discordance", GRID_DISCORDANCE)
def test_paired_binary_null_false_block_rate(n: int, discordance: float) -> None:
    assert _false_block_rate(n, discordance) <= MAX_FALSE_BLOCK


@pytest.mark.parametrize("drop", [0.0, 0.05])
@pytest.mark.parametrize("n", GRID_N)
@pytest.mark.parametrize("discordance", GRID_DISCORDANCE)
def test_paired_binary_interval_coverage(n: int, discordance: float, drop: float) -> None:
    assert _coverage(n, discordance, drop) >= MIN_COVERAGE


def test_false_block_rate_matches_the_conditional_sign_count() -> None:
    # Three discordant units all one way already give p_worse >= 0.95 under the
    # Jeffreys prior, so the rate given three discordant units is 1/8, not 0.05.
    assert binary_p_worse(3, 0) >= THRESHOLD
    assert binary_p_worse(2, 0) < THRESHOLD
