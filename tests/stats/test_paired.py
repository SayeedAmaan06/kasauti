import itertools
import math

import pytest

from kasauti.stats._special import betainc
from kasauti.stats.paired import Paired, binary_p_worse, paired_binary, paired_graded

# ---------------------------------------------------------------- paired_binary


@pytest.mark.parametrize(("n11", "disc", "n00"), [(30, 5, 10), (10, 20, 5), (0, 1, 0)])
def test_paired_binary_p_worse_is_half_when_discordant_counts_equal(
    n11: int, disc: int, n00: int
) -> None:
    # Plan test: p_worse is 0.5 within 0.02 when the two discordant counts are equal.
    result = paired_binary(n11, disc, disc, n00, seed=3)
    assert abs(result.p_worse - 0.5) <= 1e-12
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
    assert result.p_worse == 0.5
    assert -1.0 <= result.low < 0 < result.high <= 1.0


def _beta_lower_tail_by_quadrature(x: float, a: float, b: float, steps: int = 4000) -> float:
    """I_x(a, b) by Simpson's rule after substituting t = u**2 (removes the t**(a-1) pole)."""
    log_norm = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    top = math.sqrt(x)
    width = top / steps

    def density(u: float) -> float:
        if u == 0.0:
            return 0.0 if a > 0.5 else 2.0 * math.exp(log_norm)
        return 2.0 * math.exp(log_norm + (2 * a - 1) * math.log(u) + (b - 1) * math.log1p(-u * u))

    total = density(0.0) + density(top)
    for i in range(1, steps):
        total += (4.0 if i % 2 else 2.0) * density(i * width)
    return total * width / 3.0


@pytest.mark.parametrize(("n10", "n01"), [(3, 0), (5, 2), (12, 4), (1, 1), (0, 6)])
def test_paired_binary_p_worse_is_the_closed_form(n10: int, n01: int) -> None:
    # P(p01 < p10) = I_{1/2}(n01 + 1/2, n10 + 1/2) under the Dirichlet(1/2, ...) posterior.
    result = paired_binary(20, n10, n01, 7, seed=5)
    assert result.p_worse == betainc(0.5, n01 + 0.5, n10 + 0.5)
    quadrature = _beta_lower_tail_by_quadrature(0.5, n01 + 0.5, n10 + 0.5)
    assert math.isclose(result.p_worse, quadrature, abs_tol=1e-6)


def test_paired_binary_p_worse_does_not_depend_on_seed_or_draws() -> None:
    values = {
        paired_binary(30, 6, 1, 3, seed=seed, draws=draws).p_worse
        for seed, draws in itertools.product(range(5), (10, 500))
    }
    assert len(values) == 1


def test_paired_binary_p_worse_on_very_asymmetric_tables() -> None:
    worse = paired_binary(10, 40, 0, 0, seed=0)
    better = paired_binary(10, 0, 40, 0, seed=0)
    assert worse.p_worse == betainc(0.5, 0.5, 40.5)
    assert 1.0 - 1e-9 < worse.p_worse < 1.0
    assert 0.0 < better.p_worse < 1e-9
    assert math.isclose(worse.p_worse + better.p_worse, 1.0, abs_tol=1e-12)


@pytest.mark.parametrize("other_prior", [1.0, 0.25])
def test_paired_binary_p_worse_uses_the_jeffreys_prior(other_prior: float) -> None:
    # A Dirichlet(1, 1, 1, 1) or (1/4, ...) prior gives a visibly different tail on small
    # tables, so the closed-form test above would catch a wrong prior.
    n10, n01 = 3, 0
    result = paired_binary(10, n10, n01, 10, seed=0)
    wrong = betainc(0.5, n01 + other_prior, n10 + other_prior)
    assert abs(result.p_worse - wrong) > 0.005


@pytest.mark.parametrize(("n10", "n01"), [(6, 1), (1, 6)])
def test_paired_binary_interval_contains_zero_when_the_exact_tail_says_so(
    n10: int, n01: int
) -> None:
    # p_worse is 0.9748 (or 0.0252): just inside the equal-tailed 95% interval, so 0 lies
    # inside it. Monte Carlo endpoints alone excluded 0 on about half of the seeds.
    assert 0.025 < binary_p_worse(n10, n01) < 0.975
    for seed in range(40):
        result = paired_binary(293, n10, n01, 0, draws=1000, seed=seed)
        assert result.low <= 0.0 <= result.high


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


# ---------------------------------------------------------------- paired_graded


def _brute_force_p_worse(diffs: list[float]) -> float:
    """1 - P(sign-flipped sum <= observed sum), over every sign pattern of the non-zeros."""
    nonzero = [abs(d) for d in diffs if d != 0.0]
    observed = math.fsum(diffs)
    tol = 1e-9 * max(1.0, math.fsum(nonzero))
    hits = 0
    for signs in itertools.product((1.0, -1.0), repeat=len(nonzero)):
        hits += math.fsum(s * a for s, a in zip(signs, nonzero, strict=True)) <= observed + tol
    return 1.0 - hits / 2 ** len(nonzero)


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


@pytest.mark.parametrize(
    "diffs",
    [
        [0.1, -0.2, 0.05, -0.1, -0.3, 0.0],
        [0.3, -0.3, 0.1, -0.1],
        [-0.5, -0.1, -0.2, 0.4, -0.3, -0.25, 0.05, -0.15, -0.35, 0.2, -0.05, -0.45],
        [1.0, -1.0, -1.0, 0.0, -1.0, 0.0, -1.0, 1.0, -1.0, -1.0, -1.0],
    ],
)
def test_paired_graded_exact_p_worse_matches_brute_force(diffs: list[float]) -> None:
    assert math.isclose(paired_graded(diffs).p_worse, _brute_force_p_worse(diffs), abs_tol=1e-12)


def test_paired_graded_symmetric_diffs_are_not_evidence_of_a_drop() -> None:
    # 10 of the 16 sign patterns sum to at most 0, so p = 10/16 and p_worse = 6/16.
    result = paired_graded([0.3, -0.3, 0.1, -0.1])
    assert math.isclose(result.p_worse, 6 / 16, abs_tol=1e-12)


def test_paired_graded_clear_drop_has_high_p_worse() -> None:
    result = paired_graded([-0.2, -0.25, -0.15, -0.3, -0.22, -0.18] * 5)
    assert result.p_worse > 0.999
    assert result.p_worse < 1.0
    assert result.high < 0


@pytest.mark.parametrize(("n", "p_worse"), [(2, 0.75), (3, 0.875), (5, 31 / 32)])
def test_paired_graded_all_equal_drops_are_not_certain_at_tiny_n(n: int, p_worse: float) -> None:
    # The t posterior said 1.0 here; a sign-flip test cannot be surer than 1 - 2**-n.
    result = paired_graded([-0.1] * n)
    assert result == Paired(delta=-0.1, low=-0.1, high=-0.1, p_worse=p_worse)


@pytest.mark.parametrize("value", [0.0, 0.2])
def test_paired_graded_zero_variance_without_a_drop(value: float) -> None:
    result = paired_graded([value] * 5)
    assert result == Paired(delta=value, low=value, high=value, p_worse=0.0)


def test_paired_graded_zero_differences_carry_no_sign_information() -> None:
    diffs = [-0.3, -0.1, 0.2, -0.4, -0.2]
    padded = paired_graded([*diffs, 0.0, 0.0, 0.0, 0.0])
    assert padded.p_worse == paired_graded(diffs).p_worse
    # Plus-sums at most 0.2: {}, {0.1}, and each of the two 0.2s, so p = 4/32.
    assert padded.p_worse == 1.0 - 4 / 32


def test_paired_graded_single_unit_is_uninformative() -> None:
    result = paired_graded([-0.4])
    assert result.delta == -0.4
    assert result.low == -math.inf
    assert result.high == math.inf
    assert result.p_worse == 0.5


def test_paired_graded_monte_carlo_is_seeded_and_close_to_exact() -> None:
    # 17 non-zero differences: past the exact-enumeration limit, small enough to brute force.
    diffs = [-0.31, 0.12, -0.08, -0.22, 0.05, -0.4, 0.27, -0.15, -0.02]
    diffs += [-0.19, 0.33, -0.11, -0.06, 0.09, -0.25, -0.13, 0.01]
    exact = _brute_force_p_worse(diffs)
    first = paired_graded(diffs, seed=1, flips=20000)
    assert first == paired_graded(diffs, seed=1, flips=20000)
    assert first.p_worse != paired_graded(diffs, seed=2, flips=20000).p_worse
    assert abs(first.p_worse - exact) < 0.01


def test_paired_graded_monte_carlo_uses_the_add_one_estimator() -> None:
    # Every one of 99 flips sums above the observed all-negative sum: p = 1 / 100.
    result = paired_graded([-1.0 - i / 100 for i in range(40)], flips=99)
    assert result.p_worse == 1.0 - 1 / 100


@pytest.mark.parametrize(
    ("diffs", "level"), [([], 0.95), ([0.1, math.nan], 0.95), ([0.1, 0.2], 1.5)]
)
def test_paired_graded_rejects_bad_input(diffs: list[float], level: float) -> None:
    with pytest.raises(ValueError, match="paired_graded"):
        paired_graded(diffs, level)


def test_paired_graded_rejects_bad_flips() -> None:
    with pytest.raises(ValueError, match="paired_graded"):
        paired_graded([0.1, -0.2], flips=0)


def test_paired_graded_underflowing_spread_is_a_point_mass() -> None:
    result = paired_graded([1e-320, 2e-320, 1e-320])
    assert result.low == result.high == result.delta
    assert result.p_worse == 0.0


def test_paired_graded_overflowing_diffs_raise() -> None:
    with pytest.raises(ValueError, match="paired_graded"):
        paired_graded([1e200, -1e200, 3e200])


def test_paired_graded_is_fast_enough_for_a_simulation_study() -> None:
    import random
    import time

    rng = random.Random(0)
    suites = [[rng.gauss(0.0, 1.0) for _ in range(40)] for _ in range(50)]
    start = time.perf_counter()
    for diffs in suites:
        paired_graded(diffs, flips=2000)
    assert time.perf_counter() - start < 2.0
