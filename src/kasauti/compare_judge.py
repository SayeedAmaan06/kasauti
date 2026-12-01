"""Judge correction for ``kasauti.compare``: the ``1 / J`` scale and corrected deltas.

A judge-scored metric with a current calibration that can correct scores has its
levels, change and interval corrected for measured judge error. ``kasauti.compare``
re-exports ``judge_scale``.
"""

from __future__ import annotations

from kasauti.models import Calibration, MetricDelta, RunResult
from kasauti.stats.correction import corrected, corrected_change, youden

# Interval level used for the calibration widening, matching the paired_* defaults.
LEVEL = 0.95


def judge_scale(cal: Calibration | None) -> float:
    """``1 / J`` for a calibration that can correct judge scores, else 1.0.

    A corrected change is the raw one times this factor, so the gate's tolerance on a
    corrected metric is ``limit / scale`` in raw units.
    """
    if cal is None or youden(cal) <= 0 or min(cal.n0, cal.n1) < 1:
        return 1.0
    return 1.0 / youden(cal)


def usable_calibration(d: MetricDelta, head: RunResult, notes: list[str]) -> Calibration | None:
    manifest = head.manifest
    cal = manifest.calibrations.get(d.metric)
    if d.metric not in manifest.judge_metrics or cal is None:
        return None
    current = cal.rubric_hash == manifest.rubric_hashes.get(d.metric) and cal.model == (
        manifest.models.get(f"judge:{d.metric}")
    )
    if not current:
        notes.append(f"{d.metric}: calibration is for another rubric or judge; reported raw")
        return None
    if youden(cal) <= 0 or min(cal.n0, cal.n1) < 1:
        notes.append(f"{d.metric}: judge calibration cannot correct scores; reported raw")
        return None
    return cal


def maybe_correct(
    d: MetricDelta, head: RunResult, units: tuple[int, int], notes: list[str]
) -> tuple[MetricDelta, float]:
    """Bias-correct a calibrated judge metric; returns it and the factor on the change.

    Levels go through ``corrected`` with ``n`` equal to each side's unit count; the
    change and its interval go through ``stats.correction.corrected_change`` (scaled by
    ``1 / J`` and widened for the uncertainty in ``J``). ``p_worse`` is unchanged
    (dividing by a positive ``J`` keeps every sign), so it does not include the
    calibration uncertainty; ``gate.decide`` therefore also asks the corrected interval
    to exclude zero before it fails one. The corrected levels cover each run's own
    units, so ``head - base`` need not equal the paired ``delta``.
    """
    cal = usable_calibration(d, head, notes)
    if cal is None:
        return d, 1.0
    change, low, high = corrected_change(d.delta, d.low, d.high, cal, LEVEL)
    base_units, head_units = units
    update: dict[str, object] = {
        "base": corrected(d.base, base_units, cal)[0] if base_units else d.base,
        "head": corrected(d.head, head_units, cal)[0],
        "delta": change,
        "low": low,
        "high": high,
        "corrected": True,
    }
    return d.model_copy(update=update), judge_scale(cal)
