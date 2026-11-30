import math

import pytest

from kasauti.stats.multiple import holm_reject


def test_holm_hand_worked_example_in_input_order() -> None:
    # Sorted: 0.005 <= 0.05/4, 0.011 <= 0.05/3, 0.02 <= 0.05/2, 0.04 <= 0.05/1.
    # All four are rejected.
    assert holm_reject([0.04, 0.005, 0.02, 0.011]) == [True, True, True, True]


def test_holm_stops_at_first_non_rejection() -> None:
    # Sorted: 0.01 <= 0.05/4 rejects, 0.02 > 0.05/3 stops. Results keep input order.
    assert holm_reject([0.02, 0.01, 0.03, 0.04]) == [False, True, False, False]


def test_holm_later_small_p_does_not_rescue_after_stop() -> None:
    # 0.012 <= 0.05/4 = 0.0125 rejects; 0.02 > 0.05/3 stops; 0.024 would pass 0.05/2.
    assert holm_reject([0.024, 0.012, 0.02, 0.9]) == [False, True, False, False]


def test_holm_ties_are_decided_together() -> None:
    assert holm_reject([0.02, 0.02, 0.02]) == [False, False, False]
    assert holm_reject([0.01, 0.01, 0.01]) == [True, True, True]
    assert holm_reject([0.0125, 0.0125, 0.0125, 0.0125]) == [True, True, True, True]


def test_holm_single_hypothesis_is_plain_threshold() -> None:
    assert holm_reject([0.05]) == [True]
    assert holm_reject([0.0500001]) == [False]
    assert holm_reject([0.09], alpha=0.1) == [True]


def test_holm_empty_input_rejects_nothing() -> None:
    assert holm_reject([]) == []


@pytest.mark.parametrize(
    ("p_values", "alpha"),
    [([-0.1], 0.05), ([1.1], 0.05), ([math.nan], 0.05), ([0.1], 0.0), ([0.1], 1.0)],
)
def test_holm_rejects_bad_input(p_values: list[float], alpha: float) -> None:
    with pytest.raises(ValueError, match="holm_reject"):
        holm_reject(p_values, alpha)
