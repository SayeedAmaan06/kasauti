from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest

from kasauti.checks.confidence import calibration_error, silent_error_rate
from kasauti.models import Case, CaseOutput, CheckResult

ScoreFn = Callable[..., Awaitable[CheckResult]]


def test_calibration_error_zero_for_perfectly_calibrated_toy_data() -> None:
    # 0.25 bin: 1 of 4 right; 0.75 bin: 3 of 4 right; 1.0: always right.
    confidences = [0.25] * 4 + [0.75] * 4 + [1.0] * 2
    corrects = [True, False, False, False, True, True, True, False, True, True]
    assert calibration_error(confidences, corrects) == pytest.approx(0.0)


def test_calibration_error_overconfident() -> None:
    # always 0.9 confident, right half the time: error 0.4
    assert calibration_error([0.9] * 4, [True, False, True, False]) == pytest.approx(0.4)


def test_calibration_error_validates() -> None:
    assert calibration_error([], []) == 0.0
    with pytest.raises(ValueError, match="length"):
        calibration_error([0.5], [True, False])
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        calibration_error([1.5], [True])
    with pytest.raises(ValueError, match="bins"):
        calibration_error([0.5], [True], bins=0)


def test_silent_error_rate() -> None:
    confidences = [0.95, 0.8, 0.5, 0.9]
    corrects = [False, False, False, True]
    # wrong and >= 0.8: first two, over 4 fields
    assert silent_error_rate(confidences, corrects) == pytest.approx(0.5)
    assert silent_error_rate(confidences, corrects, threshold=0.9) == pytest.approx(0.25)
    assert silent_error_rate([], []) == 0.0


async def test_silent_error_check(run_check: ScoreFn) -> None:
    spec = {"check": "silent_error", "field": "bill_date"}
    case = Case(id="c1", input={}, expected={"bill_date": "2026-07-23"})

    def out(value: str, conf: float | None) -> CaseOutput:
        body: dict[str, object] = {"bill_date": value}
        if conf is not None:
            body["confidence"] = {"bill_date": conf}
        return CaseOutput(case_id="c1", trial=0, output=body)

    silent = await run_check(spec, case, out("2024-07-23", 0.8))
    flagged = await run_check(spec, case, out("2024-07-23", 0.5))
    right = await run_check(spec, case, out("2026-07-23", 0.99))
    unreported = await run_check(spec, case, out("2024-07-23", None))
    assert silent.score == 0.0
    assert not silent.passed
    assert flagged.passed
    assert right.passed
    assert unreported.score == 0.0


async def test_silent_error_custom_path_and_threshold(run_check: ScoreFn) -> None:
    spec = {
        "check": "silent_error",
        "field": "total",
        "confidence_field": "total_conf",
        "threshold": 0.95,
    }
    case = Case(id="c1", input={}, expected={"total": 10})
    out = CaseOutput(case_id="c1", trial=0, output={"total": 11, "total_conf": 0.9})
    assert (await run_check(spec, case, out)).passed
    bad_conf = CaseOutput(case_id="c1", trial=0, output={"total": 11, "total_conf": "high"})
    result = await run_check(spec, case, bad_conf)
    assert result.score == 0.0
    assert "confidence" in result.detail
