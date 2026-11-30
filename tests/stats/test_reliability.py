import math

import pytest

from kasauti.stats.reliability import outcome_consistency, pass_k


def test_pass_k_one_is_mean_trial_pass_rate() -> None:
    outcomes = [[True, True, False, True], [False, False, True, False]]
    assert math.isclose(pass_k(outcomes, 1), (3 / 4 + 1 / 4) / 2)


def test_pass_k_uses_unbiased_combinatorial_estimate() -> None:
    # C(3, 2) / C(4, 2) = 3 / 6 for the first case, C(1, 2) = 0 for the second.
    outcomes = [[True, True, False, True], [False, False, True, False]]
    assert math.isclose(pass_k(outcomes, 2), 0.25)


def test_pass_k_all_trials_needs_every_trial_to_pass() -> None:
    outcomes = [[True, True, True], [True, False, True], [True, True, True]]
    assert math.isclose(pass_k(outcomes, 3), 2 / 3)


def test_pass_k_falls_as_k_grows() -> None:
    outcomes = [[True, True, False, True, True], [True, False, True, True, True]]
    values = [pass_k(outcomes, k) for k in range(1, 6)]
    assert values == sorted(values, reverse=True)
    assert values[-1] == 0.0


def test_outcome_consistency_is_share_of_cases_whose_trials_agree() -> None:
    outcomes = [[True, True, True], [False, False, False], [True, False, True], [False, True]]
    assert outcome_consistency(outcomes) == 0.5


def test_outcome_consistency_single_trials_always_agree() -> None:
    assert outcome_consistency([[True], [False], [True]]) == 1.0


@pytest.mark.parametrize("outcomes", [[], [[True, True], []]])
def test_outcome_consistency_rejects_empty_input(outcomes: list[list[bool]]) -> None:
    with pytest.raises(ValueError, match="outcome_consistency"):
        outcome_consistency(outcomes)


@pytest.mark.parametrize(
    ("outcomes", "k"),
    [([], 1), ([[True, False]], 0), ([[True, False]], 3), ([[True], []], 1)],
)
def test_pass_k_rejects_bad_input(outcomes: list[list[bool]], k: int) -> None:
    with pytest.raises(ValueError, match="pass_k"):
        pass_k(outcomes, k)
