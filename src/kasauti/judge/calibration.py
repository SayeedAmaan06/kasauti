"""Judge calibration against human labels, and bias-corrected judge scores.

``calibrate`` measures a judge's specificity ``q0`` and sensitivity ``q1`` on human
yes/no labels. ``corrected`` turns a raw judge pass rate ``p`` into the Rogan-Gladen
estimate ``(p + q0 - 1) / (q0 + q1 - 1)`` with a confidence interval that carries the
sampling error of ``p``, ``q0`` and ``q1``, following Lee et al. (2025, arXiv
2511.21140): a delta-method standard error on Agresti-Coull style adjusted rates.
``judge_can_block`` says whether a calibration is strong and current enough for a
judge-scored metric to fail the gate; ``youden_interval`` and ``describe`` say how
firm that calibration is. Labels are read by ``kasauti.judge.labels.load_labels``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from pathlib import Path
from statistics import NormalDist
from typing import Any

from pydantic import ValidationError

from kasauti.judge.check import JudgeCheck, parse_threshold
from kasauti.judge.files import invalid_fields, read_text
from kasauti.judge.labels import Label
from kasauti.judge.rubric import Rubric
from kasauti.models import Calibration, CheckResult, CheckSpec
from kasauti.protocols import ModelClient
from kasauti.stats.intervals import wilson

logger = logging.getLogger("kasauti.judge.calibration")

MIN_LABELS = 50
# 25 of each class: with 20 the corrected interval covered about 0.92 at extreme rates.
MIN_LABELS_PER_CLASS = 25
MIN_YOUDEN = 0.5
CONCURRENCY = 4
MAX_IDS_SHOWN = 5


class CalibrationError(RuntimeError):
    """The judge could not produce a verdict on some labels."""


class CalibrationFileError(ValueError):
    """A calibration file is missing, unreadable, not UTF-8 or not a valid calibration."""


def _failure_message(labels: list[Label], results: list[CheckResult]) -> str:
    failed = [lab.id for lab, res in zip(labels, results, strict=True) if res.error]
    if not failed:
        return ""
    shown = ", ".join(failed[:MAX_IDS_SHOWN])
    more = len(failed) - MAX_IDS_SHOWN
    suffix = f" and {more} more" if more > 0 else ""
    return f"judge failed on {len(failed)} of {len(labels)} labels: {shown}{suffix}"


async def calibrate(
    rubric: Rubric,
    labels: list[Label],
    client: ModelClient,
    model: str,
    *,
    threshold: float = 1.0,
) -> Calibration:
    """Judge every label and measure the judge's sensitivity and specificity.

    The judge says yes when the share of criteria passed reaches ``threshold``, the
    same rule ``JudgeCheck`` applies, and the result records it in
    ``Calibration.threshold``. Labels are judged through ``JudgeCheck.judge_value``,
    the path ``JudgeCheck.score`` takes once it has read the check's ``field``: a
    label's ``output`` must be that field's value and its ``input`` the case input,
    both as JSON values (JSON Lines labels), for the prompt to match exactly. CSV
    labels are text and match only for text outputs. Outputs missing the field never
    reach the judge, so they are outside what a calibration measures. Any label the
    judge fails on raises ``CalibrationError``: a calibration on a silently reduced
    set would mislead.
    """
    n1 = sum(lab.human for lab in labels)
    n0 = len(labels) - n1
    if n0 == 0 or n1 == 0:
        raise ValueError("calibration needs both human yes and human no labels")
    spec = CheckSpec(check="judge", params={"threshold": threshold})
    check = JudgeCheck(spec, client=client, rubric=rubric, model=model)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def judge(label: Label) -> CheckResult:
        async with gate:
            return await check.judge_value(label.input, label.output)

    results = list(await asyncio.gather(*(judge(lab) for lab in labels)))
    failure = _failure_message(labels, results)
    if failure:
        raise CalibrationError(failure)
    pairs = list(zip(labels, results, strict=True))
    true_pos = sum(lab.human and res.passed for lab, res in pairs)
    true_neg = sum(not lab.human and not res.passed for lab, res in pairs)
    return Calibration(
        q0=true_neg / n0,
        q1=true_pos / n1,
        n0=n0,
        n1=n1,
        rubric_hash=check.rubric_hash,
        model=model,
        threshold=check.threshold,
    )


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


def _adjusted(rate: float, n: int, pseudo: float) -> tuple[float, float]:
    """Shrink ``rate`` towards 1/2 with ``pseudo`` extra trials; return (rate, trials)."""
    trials = n + pseudo
    return (rate * n + pseudo / 2) / trials, trials


def _check_level(level: float) -> None:
    if not 0.0 < level < 1.0:
        raise ValueError("level must lie strictly between 0 and 1")


def corrected(
    p: float, n: int, cal: Calibration, level: float = 0.95
) -> tuple[float, float, float]:
    """Bias-corrected judge rate and its interval: ``(estimate, low, high)``.

    ``p`` is the raw share of ``n`` independent units the judge passed (one unit per
    cluster, not per case-trial, or the interval is too narrow). The estimate is the
    Rogan-Gladen correction clipped to [0, 1]. The interval follows Lee et al. (2025):
    ``p`` is adjusted with ``z**2`` pseudo-trials and ``q0``, ``q1`` with two each, and
    the delta-method variance sums the three sources of error. A judge no better than
    chance (``q0 + q1 <= 1``, before or after the adjustment) cannot be corrected: the
    interval is the full [0, 1]; such a judge also fails ``judge_can_block``. The
    interval is centred on the adjusted estimate and then widened, if needed, to
    contain the reported point estimate.

    Measured coverage at level 0.95 (seeded simulations in the tests): 0.93 to 0.99
    with 50 labels per class; at the smallest calibration that can block (20 and 30
    labels, J near 0.5) it falls to about 0.92 at true rates near 0 or 1.
    """
    if n < 1:
        raise ValueError("n must be at least 1")
    if not 0.0 <= p <= 1.0:
        raise ValueError("p must lie in [0, 1]")
    _check_level(level)
    if cal.q0 + cal.q1 - 1 <= 0:
        logger.warning("judge is no better than chance; correction skipped")
        return _clip(p), 0.0, 1.0
    estimate = _clip((p + cal.q0 - 1) / (cal.q0 + cal.q1 - 1))
    z = NormalDist().inv_cdf(0.5 + level / 2)
    p_adj, n_adj = _adjusted(p, n, z * z)
    q0_adj, n0_adj = _adjusted(cal.q0, cal.n0, 2.0)
    q1_adj, n1_adj = _adjusted(cal.q1, cal.n1, 2.0)
    youden = q0_adj + q1_adj - 1
    if youden <= 0:
        return estimate, 0.0, 1.0
    centre = (p_adj + q0_adj - 1) / youden
    weight = _clip(centre)
    variance = (
        p_adj * (1 - p_adj) / n_adj
        + (1 - weight) ** 2 * q0_adj * (1 - q0_adj) / n0_adj
        + weight**2 * q1_adj * (1 - q1_adj) / n1_adj
    ) / youden**2
    half = z * math.sqrt(variance)
    low = min(_clip(centre - half), estimate)
    high = max(_clip(centre + half), estimate)
    return estimate, low, high


def judge_can_block(
    cal: Calibration | None, rubric_hash: str, model: str, *, threshold: float = 1.0
) -> bool:
    """True only for a current, strong calibration of this exact rubric, model and threshold.

    Both label classes must be represented: sensitivity measured on a handful of
    positive labels is not a measurement. The strength rule uses the point estimate of
    Youden's J (the plan's rule); ``youden_interval`` shows how firm that estimate is.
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


def _successes(rate: float, n: int) -> int:
    return min(n, max(0, round(rate * n)))


def youden_interval(cal: Calibration, level: float = 0.95) -> tuple[float, float]:
    """An interval for Youden's J = q0 + q1 - 1, from Wilson bounds on q0 and q1.

    Each rate gets a Wilson interval at level ``(1 + level) / 2`` (Bonferroni), and
    the bounds are added, so both rates fall inside their intervals, and J inside
    this one, with probability at least ``level``. It is deliberately conservative
    (simulated coverage near 0.99 at a nominal 0.95): it reports how firm a
    calibration is and errs towards "not firm".
    """
    _check_level(level)
    each = (1.0 + level) / 2.0
    low0, high0 = wilson(_successes(cal.q0, cal.n0), cal.n0, each)
    low1, high1 = wilson(_successes(cal.q1, cal.n1), cal.n1, each)
    return low0 + low1 - 1.0, high0 + high1 - 1.0


def describe(cal: Calibration, level: float = 0.95) -> str:
    """One line on how firm a calibration is: J, its interval and both class counts."""
    low, high = youden_interval(cal, level)
    return (
        f"judge J = {cal.q0 + cal.q1 - 1:.2f} ({level * 100:g}% interval {low:.2f} to "
        f"{high:.2f}); specificity {cal.q0:.2f} on {cal.n0} human-no labels, "
        f"sensitivity {cal.q1:.2f} on {cal.n1} human-yes labels; "
        f"threshold {cal.threshold:g}"
    )


def _counts_match(rate: float, n: int) -> bool:
    """True when ``rate`` is some whole number of labels out of ``n``."""
    return n == 0 or math.isclose(rate * n, round(rate * n), abs_tol=1e-6)


def _calibration_problem(cal: Calibration) -> str:
    rates_ok = all(math.isfinite(q) and 0.0 <= q <= 1.0 for q in (cal.q0, cal.q1))
    if not rates_ok:
        return "q0 and q1 must lie in [0, 1]"
    if cal.n0 < 0 or cal.n1 < 0:
        return "n0 and n1 must not be negative"
    if not (_counts_match(cal.q0, cal.n0) and _counts_match(cal.q1, cal.n1)):
        return "q0 and q1 must be whole label counts over n0 and n1"
    try:
        parse_threshold(cal.threshold)
    except ValueError as exc:
        return str(exc)
    return ""


def _parse_calibration(text: str) -> Calibration:
    """A ``Calibration`` from JSON text, or ``ValueError`` with value-free text.

    Validation is strict (no bool or float counts) because a hand-edited file could
    otherwise let a judge block; the rates must also be whole label counts.
    """
    data: Any = None
    decoded = True
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        decoded = False
    if not decoded or not isinstance(data, dict):
        raise ValueError("not a JSON object")
    problem = ""
    try:
        cal = Calibration.model_validate_json(text, strict=True)
    except ValidationError as exc:  # its text would echo values: keep field names only
        problem = f"invalid calibration ({invalid_fields(exc, Calibration.model_fields)})"
    if problem:
        raise ValueError(problem)
    problem = _calibration_problem(cal)
    if problem:
        raise ValueError(problem)
    return cal


def load_calibration(path: Path | str) -> Calibration:
    """Read a calibration JSON file written by ``save_calibration``. Errors name the file."""
    path = Path(path)
    text = read_text(path, CalibrationFileError)
    problem = ""
    try:
        return _parse_calibration(text)
    except ValueError as exc:  # value-free by construction
        problem = str(exc)
    raise CalibrationFileError(f"{path.name}: {problem}")


def save_calibration(cal: Calibration, path: Path | str) -> None:
    """Write ``cal`` as JSON with sorted keys and LF line endings."""
    path = Path(path)
    text = json.dumps(cal.model_dump(mode="json"), sort_keys=True, indent=2) + "\n"
    failure = ""
    try:
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except OSError as exc:
        failure = f"{path.name}: cannot write the file ({type(exc).__name__})"
    if failure:
        raise CalibrationFileError(failure)
