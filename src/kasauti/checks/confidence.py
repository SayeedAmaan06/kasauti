"""Confidence checks: the per-case ``silent_error`` check and pure calibration metrics."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from kasauti.checks.base import BaseCheck
from kasauti.checks.text import to_decimal, values_equal
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import MISSING, get_path

DEFAULT_THRESHOLD = 0.8


def _validate(confidences: Sequence[float], corrects: Sequence[bool]) -> None:
    if len(confidences) != len(corrects):
        raise ValueError("confidences and corrects must have the same length")
    if any(not 0.0 <= c <= 1.0 for c in confidences):
        raise ValueError("every confidence must be in [0, 1]")


def calibration_error(
    confidences: Sequence[float], corrects: Sequence[bool], bins: int = 10
) -> float:
    """Expected calibration error over ``bins`` equal-width confidence bins.

    The weighted mean, over bins, of the gap between mean confidence and accuracy.
    Returns 0.0 for no data.
    """
    if bins < 1:
        raise ValueError("bins must be >= 1")
    _validate(confidences, corrects)
    if not confidences:
        return 0.0
    grouped: dict[int, list[tuple[float, bool]]] = {}
    for conf, correct in zip(confidences, corrects, strict=True):
        index = min(int(conf * bins), bins - 1)
        grouped.setdefault(index, []).append((conf, correct))
    total = len(confidences)
    error = 0.0
    for members in grouped.values():
        mean_conf = sum(c for c, _ in members) / len(members)
        accuracy = sum(1 for _, ok in members if ok) / len(members)
        error += abs(mean_conf - accuracy) * len(members) / total
    return error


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


class SilentError(BaseCheck):
    """Scores 0 when ``field`` is wrong while its confidence is at or above ``threshold``.

    Confidence is read from ``confidence_field`` (default ``confidence.<field>``).
    A field with no reported confidence counts as confident: nothing flags it
    for review.
    """

    name = "silent_error"
    uses_expected = True

    def __init__(self, spec: CheckSpec) -> None:
        super().__init__(spec)
        if spec.field is None:
            raise ValueError(f"{self.name}: needs a 'field'")
        threshold = self.params.get("threshold", DEFAULT_THRESHOLD)
        if not isinstance(threshold, int | float) or not 0 <= threshold <= 1:
            raise ValueError(f"{self.name}: 'threshold' must be in [0, 1]")
        self.threshold = float(threshold)
        path = self.params.get("confidence_field", f"confidence.{spec.field}")
        if not isinstance(path, str) or not path:
            raise ValueError(f"{self.name}: 'confidence_field' must be a dotted path")
        self.confidence_path = path

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        if values_equal(self.actual(out), self.expected(case)):
            return self.result(1.0)
        raw = get_path(out.output, self.confidence_path)
        if raw is MISSING:
            return self.result(0.0, "wrong, and no confidence reported")
        confidence = to_decimal(raw) if not isinstance(raw, str) else None
        if confidence is None:
            return self.result(0.0, "wrong, and the reported confidence is not a number")
        if confidence >= Decimal(repr(self.threshold)):
            return self.result(0.0, f"wrong with confidence {confidence}")
        return self.result(1.0, "wrong but flagged by low confidence")
