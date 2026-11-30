"""The rule for when a judge-scored metric may fail the gate.

It lives apart from ``kasauti.judge.calibration`` so that ``JudgeCheck`` can apply it
without an import cycle; ``kasauti.judge.calibration.judge_can_block`` is the public
name and refers to the function defined here.
"""

from __future__ import annotations

import math

from kasauti.models import Calibration

# A calibration that can block needs 50 labels in total and at least 25 of each class.
MIN_LABELS = 50
# 25 of each class, not 20: with 20 the corrected interval covered about 0.92 at
# extreme rates where 0.95 is nominal.
MIN_LABELS_PER_CLASS = 25
MIN_YOUDEN = 0.5


def judge_can_block(
    cal: Calibration | None, rubric_hash: str, model: str, *, threshold: float = 1.0
) -> bool:
    """True only for a current, strong calibration of this exact rubric, model and threshold.

    It needs 50 labels in total and at least 25 of each class: sensitivity measured on
    a handful of positive labels is not a measurement. The strength rule uses the point
    estimate of Youden's J (the plan's rule); ``youden_interval`` shows how firm that
    estimate is.
    """
    if cal is None:
        return False
    if cal.rubric_hash != rubric_hash or cal.model != model:
        return False
    if not math.isclose(cal.threshold, threshold, abs_tol=1e-9):
        return False
    if cal.n0 + cal.n1 < MIN_LABELS or min(cal.n0, cal.n1) < MIN_LABELS_PER_CLASS:
        return False
    return cal.q0 + cal.q1 - 1 >= MIN_YOUDEN
