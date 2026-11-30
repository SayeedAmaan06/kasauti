import math
import random

import pytest

from kasauti.stats.paired import Paired, paired_binary, paired_graded

# True joint rates for (both pass, only base passes, only head passes, both fail).
TRUE_RATES = (0.62, 0.14, 0.08, 0.16)
SUITES = 2000
CASES = 50
COVERAGE_DRAWS = 1000


def _simulate_counts(rng: random.Random) -> tuple[int, int, int, int]:
    counts = [0, 0, 0, 0]
    edges = [sum(TRUE_RATES[: i + 1]) for i in range(4)]
    for _ in range(CASES):
        u = rng.random()
        counts[next(i for i, edge in enumerate(edges) if u < edge or i == 3)] += 1
    return counts[0], counts[1], counts[2], counts[3]


def test_paired_binary_interval_covers_true_change_about_95_percent() -> None:
    # Plan test: covers the true change in 93% to 97% of 2,000 seeded suites of 50 cases.
    true_delta = TRUE_RATES[2] - TRUE_RATES[1]
    rng = random.Random(20261201)
    covered = 0
    for suite in range(SUITES):
        n11, n10, n01, n00 = _simulate_counts(rng)
        result = paired_binary(n11, n10, n01, n00, draws=COVERAGE_DRAWS, seed=suite)
        covered += result.low <= true_delta <= result.high
    assert 0.93 <= covered / SUITES <= 0.97


@pytest.mark.parametrize(("n11", "disc", "n00"), [(30, 5, 10), (10, 20, 5), (0, 1, 0)])
def test_paired_binary_p_worse_is_half_when_discordant_counts_equal(
    n11: int, disc: int, n00: int
) -> None:
    # Plan test: p_worse is 0.5 within 0.02 when the two discordant counts are equal.
    result = paired_binary(n11, disc, disc, n00, seed=3)
    assert abs(result.p_worse - 0.5) <= 0.02
    assert abs(result.delta) <= 0.02


def test_paired_binary_same_seed_same_result() -> None:
    # Plan test: same seed gives the same result.
    first = paired_binary(40, 7, 3, 10, seed=11)
    again = paired_binary(40, 7, 3, 10, seed=11)
    other = paired_binary(40, 7, 3, 10, seed=12)
    assert first == again
    assert first != other


def test_paired_binary_detects_clear_drop() -> None:
    result = paired_binary(40, 15, 1, 4, seed=0)
    assert isinstance(result, Paired)
    assert result.delta < 0
    assert result.low < result.delta < result.high < 0
    assert result.p_worse > 0.99
    assert math.isclose(result.delta, (1 - 15) / 60, abs_tol=0.02)


def test_paired_binary_no_data_returns_prior() -> None:
    result = paired_binary(0, 0, 0, 0, seed=0)
    assert abs(result.p_worse - 0.5) <= 0.02
    assert -1.0 <= result.low < 0 < result.high <= 1.0


@pytest.mark.parametrize(
    ("counts", "kwargs"),
    [
        ((-1, 0, 0, 0), {}),
        ((1, 0, 0, 0), {"draws": 0}),
        ((1, 0, 0, 0), {"level": 1.0}),
    ],
)
def test_paired_binary_rejects_bad_input(
    counts: tuple[int, int, int, int], kwargs: dict[str, float]
) -> None:
    with pytest.raises(ValueError, match="paired_binary"):
        paired_binary(*counts, **kwargs)  # type: ignore[arg-type]


def test_paired_graded_matches_hand_computed_t_interval() -> None:
    diffs = [0.1, -0.2, 0.05, -0.1, -0.3, 0.0]
    result = paired_graded(diffs)
    mean = sum(diffs) / 6
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / 5)
    half = 2.571 * sd / math.sqrt(6)
    assert math.isclose(result.delta, mean, abs_tol=1e-12)
    assert math.isclose(result.low, mean - half, abs_tol=1e-3)
    assert math.isclose(result.high, mean + half, abs_tol=1e-3)
    assert 0.5 < result.p_worse < 0.95


def test_paired_graded_p_worse_is_half_for_symmetric_diffs() -> None:
    result = paired_graded([0.3, -0.3, 0.1, -0.1])
    assert math.isclose(result.p_worse, 0.5, abs_tol=1e-12)


def test_paired_graded_clear_drop_has_high_p_worse() -> None:
    result = paired_graded([-0.2, -0.25, -0.15, -0.3, -0.22, -0.18] * 5)
    assert result.p_worse > 0.999
    assert result.high < 0


@pytest.mark.parametrize(("value", "p_worse"), [(-0.1, 1.0), (0.0, 0.5), (0.2, 0.0)])
def test_paired_graded_zero_variance_is_a_point_mass(value: float, p_worse: float) -> None:
    result = paired_graded([value] * 5)
    assert result == Paired(delta=value, low=value, high=value, p_worse=p_worse)


def test_paired_graded_single_unit_is_uninformative() -> None:
    result = paired_graded([-0.4])
    assert result.delta == -0.4
    assert result.low == -math.inf
    assert result.high == math.inf
    assert result.p_worse == 0.5


@pytest.mark.parametrize(
    ("diffs", "level"), [([], 0.95), ([0.1, math.nan], 0.95), ([0.1, 0.2], 1.5)]
)
def test_paired_graded_rejects_bad_input(diffs: list[float], level: float) -> None:
    with pytest.raises(ValueError, match="paired_graded"):
        paired_graded(diffs, level)


def test_paired_graded_underflowing_spread_is_a_point_mass() -> None:
    result = paired_graded([1e-320, 2e-320, 1e-320])
    assert result.low == result.high == result.delta
    assert result.p_worse == 0.0


def test_paired_graded_overflowing_diffs_raise() -> None:
    with pytest.raises(ValueError, match="paired_graded"):
        paired_graded([1e200, -1e200, 3e200])
