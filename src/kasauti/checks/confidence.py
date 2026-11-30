"""Confidence checks: the per-case ``silent_error`` check and pure calibration metrics."""

from __future__ import annotations

import math
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

from kasauti.checks.base import BaseCheck, CheckError
from kasauti.checks.text import to_decimal, values_equal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import MISSING, get_path

DEFAULT_THRESHOLD = 0.8
# A Brier score of 0.75 means the confidence is on the right side of 0.5.
DEFAULT_BRIER_PASS = 0.75


def _validate(confidences: Sequence[float], corrects: Sequence[bool]) -> None:
    if len(confidences) != len(corrects):
        raise ValueError("confidences and corrects must have the same length")
    if any(not 0.0 <= c <= 1.0 for c in confidences):
        raise ValueError("every confidence must be in [0, 1]")


def _binned(
    confidences: Sequence[float], corrects: Sequence[bool], bins: int
) -> list[tuple[int, float, float]]:
    """Per non-empty equal-width bin: (size, mean confidence, accuracy)."""
    if bins < 1:
        raise ValueError("bins must be >= 1")
    _validate(confidences, corrects)
    grouped: dict[int, list[tuple[float, bool]]] = {}
    for conf, correct in zip(confidences, corrects, strict=True):
        index = min(int(conf * bins), bins - 1)
        grouped.setdefault(index, []).append((conf, correct))
    return [
        (
            len(members),
            sum(c for c, _ in members) / len(members),
            sum(1 for _, ok in members if ok) / len(members),
        )
        for members in grouped.values()
    ]


def calibration_error(
    confidences: Sequence[float], corrects: Sequence[bool], bins: int = 10
) -> float:
    """Expected calibration error over ``bins`` equal-width confidence bins.

    The weighted mean, over bins, of the gap between mean confidence and accuracy.
    Returns 0.0 for no data.

    This estimator is biased upward at small n: sampling noise in each bin's
    accuracy never cancels in ``abs``. A perfectly calibrated model scores about
    0.14 at n=50 with 10 bins. Use fewer ``bins``, more data, or
    ``debiased_calibration_error`` before gating on it; for a per-case gate use
    the ``brier`` check, a proper scoring rule.
    """
    binned = _binned(confidences, corrects, bins)
    total = len(confidences)
    return sum(abs(conf - acc) * size / total for size, conf, acc in binned)


def debiased_calibration_error(
    confidences: Sequence[float], corrects: Sequence[bool], bins: int = 10
) -> float:
    """Debiased L2 calibration error (Kumar, Liang and Ma, 2019), on the ECE scale.

    Each bin's squared gap has its expected sampling noise ``acc * (1 - acc) /
    (size - 1)`` removed before weighting; the root of the (floored at 0) sum
    is returned. Near 0 for a calibrated model even at small n.
    """
    binned = _binned(confidences, corrects, bins)
    total = len(confidences)
    squared = sum(
        ((conf - acc) ** 2 - acc * (1 - acc) / max(size - 1, 1)) * size / total
        for size, conf, acc in binned
    )
    return math.sqrt(max(squared, 0.0))


def silent_error_rate(
    confidences: Sequence[float],
    corrects: Sequence[bool],
    threshold: float = DEFAULT_THRESHOLD,
) -> float:
    """Share of fields that are wrong while reported at or above ``threshold`` confidence."""
    _validate(confidences, corrects)
    if not confidences:
        return 0.0
    silent = sum(
        1 for c, ok in zip(confidences, corrects, strict=True) if not ok and c >= threshold
    )
    return silent / len(confidences)


class _NotANumber:
    """Marker: the reported confidence is not a number."""


NOT_A_NUMBER = _NotANumber()


OUT_OF_RANGE = "reported confidence is outside [0, 1]; report a probability, not a percentage"


class _ConfidenceCheck(BaseCheck):
    """Reads the confidence for ``field`` from ``confidence_field``.

    ``confidence_field`` defaults to ``confidence.<field>``.
    """

    uses_expected = True

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        if spec.field is None:
            raise ValueError(f"{self.name}: needs a 'field'")
        path = self.params.get("confidence_field", f"confidence.{spec.field}")
        if not isinstance(path, str) or not path:
            raise ValueError(f"{self.name}: 'confidence_field' must be a dotted path")
        self.confidence_path = path

    def confidence(self, out: CaseOutput) -> Decimal | _NotANumber | None:
        """The confidence, ``None`` when unreported, ``NOT_A_NUMBER`` when not a number."""
        raw = get_path(out.output, self.confidence_path)
        if raw is MISSING:
            return None
        confidence = to_decimal(raw) if not isinstance(raw, str) else None
        if confidence is None:
            return NOT_A_NUMBER
        if not 0 <= confidence <= 1:
            raise CheckError(OUT_OF_RANGE)
        return confidence


class SilentError(_ConfidenceCheck):
    """Scores 0 when ``field`` is wrong while its confidence is at or above ``threshold``.

    A field with no reported confidence counts as confident: nothing flags it
    for review. A confidence outside [0, 1] is a check error even when the field is
    right, since on a 0-100 scale every wrong field would look confident.
    """

    name = "silent_error"
    optional_params = frozenset({"threshold", "confidence_field"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        threshold = self.params.get("threshold", DEFAULT_THRESHOLD)
        if not isinstance(threshold, int | float) or not 0 <= threshold <= 1:
            raise ValueError(f"{self.name}: 'threshold' must be in [0, 1]")
        self.threshold = float(threshold)

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        correct = values_equal(self.actual(out), self.expected(case))
        confidence = self.confidence(out)
        if correct:
            return self.result(1.0)
        if confidence is None:
            return self.result(0.0, "wrong, and no confidence reported")
        if isinstance(confidence, _NotANumber):
            return self.result(0.0, "wrong, and the reported confidence is not a number")
        if confidence >= Decimal(repr(self.threshold)):
            return self.result(0.0, f"wrong with confidence {confidence}")
        return self.result(1.0, "wrong but flagged by low confidence")


class Brier(_ConfidenceCheck):
    """Per-case Brier score: ``1 - (confidence - correct)^2``, graded in [0, 1].

    A proper scoring rule, so its mean over cases gates calibration without the
    small-sample bias of binned ECE. Passes at ``pass_threshold`` (default 0.75:
    the confidence is on the right side of 0.5). An unreported confidence counts
    as 1.0, as in ``silent_error``; a non-numeric one scores 0.
    """

    name = "brier"
    optional_params = frozenset({"confidence_field", "pass_threshold"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        threshold = self.params.get("pass_threshold", DEFAULT_BRIER_PASS)
        if not isinstance(threshold, int | float) or not 0 <= threshold <= 1:
            raise ValueError(f"{self.name}: 'pass_threshold' must be in [0, 1]")
        self.pass_threshold = float(threshold)

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        correct = 1.0 if values_equal(self.actual(out), self.expected(case)) else 0.0
        confidence = self.confidence(out)
        if isinstance(confidence, _NotANumber):
            return self.result(0.0, "the reported confidence is not a number", passed=False)
        detail = "no confidence reported; counted as 1.0" if confidence is None else ""
        conf = 1.0 if confidence is None else float(confidence)
        score = 1.0 - (conf - correct) ** 2
        return self.result(score, detail, passed=score >= self.pass_threshold)
