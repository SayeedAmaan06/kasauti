import pytest

from kasauti.stats.intervals import wilson


def test_wilson_8_of_10_matches_reference() -> None:
    # Plan test: Wilson for 8 of 10 is 0.490 to 0.943.
    low, high = wilson(8, 10)
    assert round(low, 3) == 0.490
    assert round(high, 3) == 0.943


def test_wilson_extremes_stay_inside_unit_interval() -> None:
    low, high = wilson(0, 20)
    assert low == 0.0
    assert 0.0 < high < 0.2
    low, high = wilson(20, 20)
    assert high == 1.0
    assert 0.8 < low < 1.0


def test_wilson_wider_at_higher_level() -> None:
    low95, high95 = wilson(30, 50)
    low99, high99 = wilson(30, 50, level=0.99)
    assert low99 < low95 < high95 < high99


def test_wilson_no_trials_is_uninformative() -> None:
    assert wilson(0, 0) == (0.0, 1.0)


@pytest.mark.parametrize(
    ("k", "n", "level"),
    [(-1, 10, 0.95), (11, 10, 0.95), (0, -1, 0.95), (5, 10, 0.0), (5, 10, 1.0)],
)
def test_wilson_rejects_bad_input(k: int, n: int, level: float) -> None:
    with pytest.raises(ValueError, match="wilson"):
        wilson(k, n, level)
