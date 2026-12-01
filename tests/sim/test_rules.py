"""Each rule's decision on hand-worked tables."""

from __future__ import annotations

import itertools
import math

import pytest

from kasauti.stats.paired import binary_p_worse
from sim import rules, shipped


def test_fixed_rule_is_the_difference_of_averages_against_the_tolerance() -> None:
    # 3 base-only and 1 head-only of 50: head minus base is -2/50 = -0.04.
    assert rules.mean_diff(50, 3, 1) == pytest.approx(-0.04)
    assert rules.fixed_blocks(50, 3, 1, 0.0)
    assert rules.fixed_blocks(50, 3, 1, 0.02)
    assert not rules.fixed_blocks(50, 3, 1, 0.05)
    # Exactly at the tolerance is not beyond it.
    assert not rules.fixed_blocks(4, 1, 0, 0.25)


def test_clt_p_worse_by_hand() -> None:
    # n = 10, four drops: mean -0.4, var (4 - 10 * 0.16) / 9, se sqrt(var / 10).
    se = math.sqrt((4 - 1.6) / 9 / 10)
    expected = 0.5 * (1 + math.erf(0.4 / se / math.sqrt(2)))
    assert rules.clt_p_worse(10, 4, 0) == pytest.approx(expected, abs=1e-12)
    assert expected == pytest.approx(0.99284, abs=1e-5)


def test_clt_edge_cases() -> None:
    assert rules.clt_p_worse(30, 0, 0) == 0.0  # nothing moved
    assert rules.clt_p_worse(5, 5, 0) == 1.0  # every unit dropped: zero spread
    assert rules.clt_p_worse(5, 0, 5) == 0.0
    assert rules.clt_p_worse(1, 1, 0) == 1.0
    assert rules.clt_p_worse(40, 3, 3) == pytest.approx(0.5)
    assert rules.clt_blocks(10, 4, 0, 0.0, 0.99)
    assert not rules.clt_blocks(10, 4, 0, 0.0, 0.995)
    assert not rules.clt_blocks(10, 4, 0, 0.5, 0.5)


def _brute_bootstrap(n: int, n10: int, n01: int) -> float:
    diffs = [-1] * n10 + [1] * n01 + [0] * (n - n10 - n01)
    worse = sum(sum(pick) < 0 for pick in itertools.product(diffs, repeat=n))
    return worse / n**n


@pytest.mark.parametrize(
    ("n", "n10", "n01"),
    [(2, 1, 0), (2, 1, 1), (3, 1, 1), (4, 2, 1), (5, 2, 1), (5, 3, 2), (5, 5, 0), (4, 1, 3)],
)
def test_bootstrap_is_the_exact_resampling_probability(n: int, n10: int, n01: int) -> None:
    assert rules.bootstrap_p_worse(n, n10, n01) == pytest.approx(
        _brute_bootstrap(n, n10, n01), abs=1e-12
    )


def test_bootstrap_by_hand() -> None:
    # One drop in two pairs: a resample is worse unless both picks are the zero.
    assert rules.bootstrap_p_worse(2, 1, 0) == pytest.approx(0.75)
    # One drop and one rise: worse only when both picks are the drop.
    assert rules.bootstrap_p_worse(2, 1, 1) == pytest.approx(0.25)
    assert rules.bootstrap_p_worse(30, 0, 0) == 0.0
    assert rules.bootstrap_p_worse(30, 0, 4) == 0.0
    assert rules.bootstrap_blocks(2, 1, 0, 0.0, 0.75)
    assert not rules.bootstrap_blocks(2, 1, 0, 0.0, 0.76)
    assert not rules.bootstrap_blocks(2, 1, 0, 0.5, 0.5)


def test_rules_reject_impossible_tables() -> None:
    with pytest.raises(ValueError, match="n10 \\+ n01 <= n"):
        rules.mean_diff(3, 2, 2)
    with pytest.raises(ValueError, match="n >= 1"):
        rules.bootstrap_p_worse(0, 0, 0)


def test_shipped_p_worse_by_hand() -> None:
    # I_{1/2}(1/2, 3/2) = 1/2 + 1/pi, from the substitution t = sin^2(theta).
    assert shipped.p_worse(1, 0) == pytest.approx(0.5 + 1 / math.pi, abs=1e-12)
    assert shipped.p_worse(4, 4) == 0.5
    assert shipped.p_worse(3, 1) == binary_p_worse(3, 1)


def _table_with_p_worse(low: float, high: float) -> tuple[int, int]:
    for n01 in range(10):
        for n10 in range(n01, 60):
            if low <= shipped.p_worse(n10, n01) < high:
                return n10, n01
    raise AssertionError("no table in range")


def test_shipped_single_metric_needs_both_halves() -> None:
    table = (8, 1)  # p_worse about 0.99, raw delta -7 / 50 = -0.14
    assert shipped.p_worse(*table) > 0.98
    assert shipped.raw_delta(50, *table) == -0.14
    assert shipped.blocks(50, [table], [0.05], 0.95)
    assert not shipped.blocks(50, [table], [0.15], 0.95)  # inside the tolerance
    assert not shipped.blocks(50, [table], [0.0], 0.999)  # evidence too weak
    # delta exactly at -max_drop is not beyond it.
    assert not shipped.blocks(50, [table], [0.14], 0.95)


def test_shipped_holm_step_down_versus_per_metric() -> None:
    # Two metrics with p_worse in [0.95, 0.975): each alone survives at 0.95, but Holm
    # first needs one p below 0.05 / 2.
    weak = _table_with_p_worse(0.95, 0.975)
    family = [weak, weak]
    assert shipped.survivors(family, 0.95, holm=False) == [0, 1]
    assert shipped.survivors(family, 0.95, holm=True) == []
    assert shipped.blocks(100, family, [0.0, 0.0], 0.95, holm=False)
    assert not shipped.blocks(100, family, [0.0, 0.0], 0.95, holm=True)
    # A strong first metric lets the step-down reach the weak one at alpha / 1.
    strong = (30, 0)
    family = [strong, weak]
    assert shipped.survivors(family, 0.95, holm=True) == [0, 1]
    assert shipped.blocks(100, family, [0.5, 0.0], 0.95)
    assert not shipped.blocks(100, family, [0.5, 0.5], 0.95)


def test_shipped_worst_survivor_reads_the_raw_delta() -> None:
    assert shipped.worst_survivor(100, [(30, 0), (2, 1)], 0.95) == -0.3
    assert shipped.worst_survivor(100, [(2, 1)], 0.95) is None
    assert not shipped.may_survive(0, 0, 0.9)
    assert shipped.may_survive(30, 0, 0.99)
    assert shipped.survivors([], 0.95, holm=True) == []
