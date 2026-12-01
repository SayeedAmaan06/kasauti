import itertools
import math
import random
import time
from collections.abc import Callable

import pytest

from kasauti.stats.paired import paired_binary, paired_graded
from kasauti.stats.power import _min_n10_beyond, detectable_drop, detectable_drop_graded


def test_detectable_drop_shrinks_as_n_grows() -> None:
    # Plan test: detectable_drop shrinks as n grows.
    drops = [detectable_drop(n, 0.2) for n in (30, 60, 120, 300)]
    assert all(later < earlier for earlier, later in itertools.pairwise(drops))
    assert 0.0 < drops[-1] < drops[0] < 1.0


def test_detectable_drop_same_seed_same_result() -> None:
    assert detectable_drop(100, 0.15, seed=4) == detectable_drop(100, 0.15, seed=4)


def test_detectable_drop_grows_with_discordance_and_power() -> None:
    assert detectable_drop(200, 0.05) < detectable_drop(200, 0.3)
    assert detectable_drop(200, 0.2, power=0.5) < detectable_drop(200, 0.2, power=0.9)


# The speed bound is in units of a fixed pure-Python workload timed in the same test,
# so a loaded or slow machine slows both sides alike. n = 300 takes about 5 units here.
SPEED_UNITS = 50


def _reference_seconds() -> float:
    """200,000 seeded random draws summed: the yardstick the speed tests measure with."""
    start = time.perf_counter()
    rng = random.Random(0)
    total = 0.0
    for _ in range(200_000):
        total += rng.random()
    assert total > 0.0
    return time.perf_counter() - start


def _in_reference_units(work: Callable[[], object]) -> float:
    """``work``'s wall time over the yardstick's, taken before and after (the slower)."""
    before = _reference_seconds()
    start = time.perf_counter()
    work()
    elapsed = time.perf_counter() - start
    return elapsed / max(before, _reference_seconds())


def test_detectable_drop_is_fast_for_300_units() -> None:
    assert _in_reference_units(lambda: detectable_drop(300, 0.2)) < SPEED_UNITS


def test_detectable_drop_agrees_with_paired_binary() -> None:
    # A drop of the reported size, laid out at its expected counts, should be flagged.
    n, disc = 200, 0.2
    drop = detectable_drop(n, disc, power=0.5)
    n01 = round(n * disc / 2)
    n10 = round(n * (disc / 2 + drop))
    result = paired_binary(n - n01 - n10, n10, n01, 0, seed=0)
    assert result.p_worse >= 0.93


def test_detectable_drop_tiny_suite_is_undetectable() -> None:
    assert detectable_drop(1, 0.2) == math.inf


def test_detectable_drop_zero_tolerance_is_unchanged() -> None:
    # p_worse >= 0.95 already implies delta < 0, so max_drop = 0 adds nothing.
    assert detectable_drop(150, 0.2, max_drop=0.0) == detectable_drop(150, 0.2)


def test_detectable_drop_counts_the_tolerance() -> None:
    # A small tolerance is already implied by p_worse >= 0.95; a large one binds.
    drops = [detectable_drop(100, 0.1, max_drop=m) for m in (0.0, 0.02, 0.05, 0.1, 0.15)]
    assert all(later >= earlier for earlier, later in itertools.pairwise(drops))
    assert drops[0] < drops[3] < drops[4]
    assert drops[3] > 0.1
    assert drops[4] > 0.15


def test_detectable_drop_with_tolerance_is_monotone_in_n() -> None:
    drops = [detectable_drop(n, 0.1, max_drop=0.03) for n in (30, 60, 120, 300)]
    assert all(later <= earlier for earlier, later in itertools.pairwise(drops))


def test_detectable_drop_with_tolerance_is_fast_for_300_units() -> None:
    assert _in_reference_units(lambda: detectable_drop(300, 0.2, max_drop=0.03)) < SPEED_UNITS


def _full_rule_power(n: int, disc: float, drop: float, max_drop: float, suites: int) -> float:
    rng = random.Random(77)
    p10, p01 = disc / 2 + drop, disc / 2
    flagged = 0
    for suite in range(suites):
        n10 = n01 = 0
        for _ in range(n):
            u = rng.random()
            n10 += u < p10
            n01 += p10 <= u < p10 + p01
        result = paired_binary(n - n10 - n01, n10, n01, 0, draws=300, seed=suite)
        # The gate's change is the raw paired difference, head minus base.
        flagged += result.p_worse >= 0.95 and (n01 - n10) / n < -max_drop
    return flagged / suites


def test_tolerance_part_reads_the_raw_difference_not_the_posterior_mean() -> None:
    # n = 20, max_drop 0.24: the raw change (0 - n10) / 20 is below -0.24 from n10 = 5.
    # The posterior mean (n01 - n10) / (n + 2) would need n10 = 6.
    assert _min_n10_beyond(0, 20, 0.24) == 5
    assert _min_n10_beyond(2, 40, 0.1) == 7


@pytest.mark.parametrize(("n", "max_drop"), [(100, 0.0), (100, 0.05), (300, 0.03)])
def test_detectable_drop_has_the_stated_power_under_the_full_rule(n: int, max_drop: float) -> None:
    drop = detectable_drop(n, 0.1, max_drop=max_drop)
    assert abs(_full_rule_power(n, 0.1, drop, max_drop, suites=400) - 0.8) <= 0.06


def test_detectable_drop_rejects_bad_tolerance() -> None:
    with pytest.raises(ValueError, match="detectable_drop"):
        detectable_drop(50, 0.1, max_drop=-0.01)
    with pytest.raises(ValueError, match="detectable_drop"):
        detectable_drop(50, 0.1, max_drop=1.0)


# ---------------------------------------------------------------- detectable_drop_graded


def test_detectable_drop_graded_matches_the_t_power_formula() -> None:
    # (t_{0.95, 29} + t_{0.80, 29}) * sd / sqrt(n) = (1.699 + 0.854) * 0.2 / sqrt(30).
    expected = (1.6991 + 0.8538) * 0.2 / math.sqrt(30)
    assert math.isclose(detectable_drop_graded(30, 0.2), expected, abs_tol=1e-3)


def test_detectable_drop_graded_counts_the_tolerance() -> None:
    se = 0.2 / math.sqrt(30)
    # The tolerance binds when max_drop exceeds t_{0.95} * se; then drop = max_drop + t_{0.8} * se.
    assert math.isclose(
        detectable_drop_graded(30, 0.2, max_drop=0.1), 0.1 + 0.8538 * se, abs_tol=1e-3
    )
    assert detectable_drop_graded(30, 0.2, max_drop=0.01) == detectable_drop_graded(30, 0.2)


def test_detectable_drop_graded_shrinks_with_n_and_grows_with_sd() -> None:
    drops = [detectable_drop_graded(n, 0.3) for n in (10, 30, 100, 300)]
    assert all(later < earlier for earlier, later in itertools.pairwise(drops))
    assert detectable_drop_graded(50, 0.1) < detectable_drop_graded(50, 0.4)


@pytest.mark.parametrize("n", [0, 1, 4])
def test_detectable_drop_graded_is_infinite_when_undefined(n: int) -> None:
    # n < 2 has no t distribution; n = 4 cannot reach p_worse 0.95 (1 - 2**-4 < 0.95).
    assert detectable_drop_graded(n, 0.2) == math.inf


def test_detectable_drop_graded_zero_spread_is_the_tolerance() -> None:
    assert detectable_drop_graded(30, 0.0, max_drop=0.04) == 0.04


@pytest.mark.parametrize("max_drop", [0.0, 0.08])
def test_detectable_drop_graded_has_the_stated_power_by_simulation(max_drop: float) -> None:
    n, sd = 30, 0.2
    drop = detectable_drop_graded(n, sd, max_drop=max_drop)
    rng = random.Random(5)
    suites, flagged = 400, 0
    for suite in range(suites):
        diffs = [rng.gauss(-drop, sd) for _ in range(n)]
        result = paired_graded(diffs, seed=suite, flips=999)
        flagged += result.p_worse >= 0.95 and result.delta < -max_drop
    assert abs(flagged / suites - 0.8) <= 0.06


@pytest.mark.parametrize(
    "kwargs",
    [{"sd": -0.1}, {"sd": math.nan}, {"power": 1.0}, {"p_threshold": 0.4}, {"max_drop": -0.1}],
)
def test_detectable_drop_graded_rejects_bad_input(kwargs: dict[str, float]) -> None:
    args = {"sd": 0.2, **kwargs}
    with pytest.raises(ValueError, match="detectable_drop_graded"):
        detectable_drop_graded(30, **args)


@pytest.mark.parametrize(
    ("n", "disc", "kwargs"),
    [
        (0, 0.2, {}),
        (10, -0.1, {}),
        (10, 1.0, {}),
        (10, 0.2, {"power": 1.0}),
        (10, 0.2, {"p_threshold": 0.0}),
        (10, 0.2, {"draws": 0}),
    ],
)
def test_detectable_drop_rejects_bad_input(n: int, disc: float, kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError, match="detectable_drop"):
        detectable_drop(n, disc, **kwargs)  # type: ignore[arg-type]
