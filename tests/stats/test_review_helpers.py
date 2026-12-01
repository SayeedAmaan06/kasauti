"""The helpers compare reads: raw paired change, observed detectable drop, judge widening."""

from __future__ import annotations

import pytest

from kasauti.models import Calibration
from kasauti.stats.correction import corrected_change, youden
from kasauti.stats.paired import binary_counts, paired_binary, paired_change
from kasauti.stats.power import diffs_detectable_drop, observed_detectable_drop

CAL = Calibration(q0=0.9, q1=0.8, n0=40, n1=40, rubric_hash="rh", model="m")


def test_binary_change_is_raw_with_the_posterior_interval() -> None:
    base = [1.0] * 40
    head = [0.0] * 8 + [1.0] * 32
    change = paired_change(base, head, binary=True, draws=2000)
    posterior = paired_binary(*binary_counts(base, head), draws=2000)
    assert change.delta == -0.2
    assert (change.low, change.high, change.p_worse) == (
        posterior.low,
        posterior.high,
        posterior.p_worse,
    )
    assert posterior.delta > -0.2  # the posterior median is shrunk toward zero


def test_lower_is_better_reads_the_rise_tail_without_flipping() -> None:
    same = paired_change([0.0] * 30, [0.0] * 30, binary=False, lower_is_better=True)
    assert same.p_worse == 0.0
    rise = paired_change(
        [0.0] * 30, [1.0 + i for i in range(30)], binary=False, lower_is_better=True
    )
    assert 0.99 < rise.p_worse < 1.0
    assert rise.low < rise.delta < rise.high
    fall = paired_change(
        [1.0 + i for i in range(30)], [0.0] * 30, binary=False, lower_is_better=True
    )
    assert fall.p_worse == 0.0
    assert fall.high < 0


def test_paired_change_refuses_no_units() -> None:
    with pytest.raises(ValueError, match="paired_change"):
        paired_change([], [], binary=True)


def test_observed_detectable_drop_never_assumes_zero_disagreement() -> None:
    drop = observed_detectable_drop(40, 0)
    assert drop is not None
    assert drop > 0.0
    noisier = observed_detectable_drop(40, 10)
    assert noisier is not None
    assert noisier > drop
    assert observed_detectable_drop(3, 0) is None
    with pytest.raises(ValueError, match="observed_detectable_drop"):
        observed_detectable_drop(10, 11)


def test_diffs_detectable_drop_is_none_without_spread() -> None:
    assert diffs_detectable_drop([0.0] * 30) is None
    assert diffs_detectable_drop([0.1]) is None
    spread = diffs_detectable_drop([0.1 * (i % 3 - 1) for i in range(30)], max_drop=0.02)
    assert spread is not None
    assert spread > 0.02


def test_corrected_change_scales_and_widens() -> None:
    j = youden(CAL)
    change, low, high = corrected_change(-0.1, -0.2, 0.0, CAL)
    assert change == pytest.approx(-0.1 / j)
    assert low is not None
    assert high is not None
    assert high - low > 0.2 / j
    assert corrected_change(-0.1, None, None, CAL) == (pytest.approx(-0.1 / j), None, None)
    with pytest.raises(ValueError, match="corrected_change"):
        corrected_change(0.0, 0.0, 0.0, CAL.model_copy(update={"q0": 0.5, "q1": 0.5}))


def test_corrected_change_with_delta_outside_the_interval_keeps_it_inside() -> None:
    change, low, high = corrected_change(-0.5, -0.45, -0.2, CAL)
    assert low is not None
    assert high is not None
    assert low <= change <= high
