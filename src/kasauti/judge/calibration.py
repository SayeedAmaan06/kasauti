"""Judge calibration against human labels, and bias-corrected judge scores.

``calibrate`` measures a judge's specificity ``q0`` and sensitivity ``q1`` on human
yes/no labels. ``corrected`` turns a raw judge pass rate ``p`` into the Rogan-Gladen
estimate ``(p + q0 - 1) / (q0 + q1 - 1)`` with a confidence interval that carries the
sampling error of ``p``, ``q0`` and ``q1``, following Lee et al. (2025, arXiv
2511.21140): a delta-method standard error on Agresti-Coull style adjusted rates.
``judge_can_block`` says whether a calibration is strong and current enough for a
judge-scored metric to fail the gate.
"""

from __future__ import annotations

import asyncio
import csv
import logging
import math
from pathlib import Path
from statistics import NormalDist
from typing import Any

from pydantic import Field

from kasauti.judge.check import JudgeCheck
from kasauti.judge.rubric import Rubric
from kasauti.judge.rubric import rubric_hash as hash_rubric
from kasauti.models import Calibration, CheckResult, CheckSpec, Model
from kasauti.protocols import ModelClient

logger = logging.getLogger("kasauti.judge.calibration")

MIN_LABELS = 50
MIN_LABELS_PER_CLASS = 20
MIN_YOUDEN = 0.5
CONCURRENCY = 4
MAX_IDS_SHOWN = 5
_YES = frozenset({"yes", "y", "true", "t", "1"})
_NO = frozenset({"no", "n", "false", "f", "0"})
_REQUIRED_COLUMNS = ("id", "output", "human")


class CalibrationError(RuntimeError):
    """The judge could not produce a verdict on some labels."""


class Label(Model):
    """One judged item with a human yes/no verdict."""

    id: str = Field(min_length=1)
    output: str
    human: bool
    input: str = ""


def _parse_human(value: str, line: int) -> bool:
    text = value.strip().lower()
    if text in _YES:
        return True
    if text in _NO:
        return False
    raise ValueError(f"line {line}: 'human' must be yes or no")


def _row_label(row: dict[str | Any, str | Any], line: int) -> Label:
    """One CSV row as a ``Label``. Errors name the line, never the cell values."""
    values = [row.get(column) for column in _REQUIRED_COLUMNS]
    if any(not isinstance(value, str) for value in values) or None in row:
        raise ValueError(f"line {line}: expected the columns id, output, human")
    label_id, output, human = (str(value) for value in values)
    if not label_id.strip():
        raise ValueError(f"line {line}: empty id")
    return Label(
        id=label_id,
        output=output,
        human=_parse_human(human, line),
        input=row.get("input") or "",
    )


def load_labels(path: Path | str) -> list[Label]:
    """Read a label CSV with columns ``id``, ``output``, ``human`` and optional ``input``."""
    path = Path(path)
    labels: list[Label] = []
    # utf-8-sig is UTF-8 that also accepts the byte-order mark spreadsheets write.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [c for c in _REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path.name}: missing column(s): {', '.join(missing)}")
        problem = ""
        try:
            labels = [_row_label(row, reader.line_num) for row in reader]
        except csv.Error:
            problem = f"line {reader.line_num}: malformed CSV"
        except ValueError as exc:  # raised by _row_label, value-free by construction
            problem = str(exc)
        if problem:
            raise ValueError(f"{path.name}: {problem}")
    ids = [lab.id for lab in labels]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"{path.name}: duplicate label id(s): {', '.join(duplicates)}")
    return labels


async def calibrate(
    rubric: Rubric, labels: list[Label], client: ModelClient, model: str
) -> Calibration:
    """Judge every label and measure the judge's sensitivity and specificity.

    The judge says yes when it passes every criterion, the same rule ``JudgeCheck``
    uses for ``passed`` by default (threshold 1.0). A check run with a lower
    ``threshold`` makes a different decision, which this calibration does not
    describe. Any label the judge fails on raises
    ``CalibrationError``: a calibration on a silently reduced set would mislead.
    """
    n1 = sum(lab.human for lab in labels)
    n0 = len(labels) - n1
    if n0 == 0 or n1 == 0:
        raise ValueError("calibration needs both human yes and human no labels")
    check = JudgeCheck(CheckSpec(check="judge"), client=client, rubric=rubric, model=model)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def judge(label: Label) -> CheckResult:
        async with gate:
            return await check.judge_text(label.input, label.output)

    results = await asyncio.gather(*(judge(lab) for lab in labels))
    failed = [lab.id for lab, res in zip(labels, results, strict=True) if res.error]
    if failed:
        shown = ", ".join(failed[:MAX_IDS_SHOWN])
        more = len(failed) - MAX_IDS_SHOWN
        suffix = f" and {more} more" if more > 0 else ""
        raise CalibrationError(
            f"judge failed on {len(failed)} of {len(labels)} labels: {shown}{suffix}"
        )
    pairs = list(zip(labels, results, strict=True))
    true_pos = sum(lab.human and res.passed for lab, res in pairs)
    true_neg = sum(not lab.human and not res.passed for lab, res in pairs)
    return Calibration(
        q0=true_neg / n0,
        q1=true_pos / n1,
        n0=n0,
        n1=n1,
        rubric_hash=hash_rubric(rubric),
        model=model,
    )


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


def _adjusted(rate: float, n: int, pseudo: float) -> tuple[float, float]:
    """Shrink ``rate`` towards 1/2 with ``pseudo`` extra trials; return (rate, trials)."""
    trials = n + pseudo
    return (rate * n + pseudo / 2) / trials, trials


def corrected(
    p: float, n: int, cal: Calibration, level: float = 0.95
) -> tuple[float, float, float]:
    """Bias-corrected judge rate and its interval: ``(estimate, low, high)``.

    ``p`` is the raw share of ``n`` independent units the judge passed (one unit per
    cluster, not per case-trial, or the interval is too narrow). The estimate is the
    Rogan-Gladen correction clipped to [0, 1]. The interval follows Lee et al. (2025):
    ``p`` is adjusted with ``z**2`` pseudo-trials and ``q0``, ``q1`` with two each, and
    the delta-method variance sums the three sources of error. A judge no better than
    chance (``q0 + q1 <= 1``) cannot be corrected: the raw rate comes back with the
    full interval [0, 1]; such a judge also fails ``judge_can_block``. The interval is
    centred on the adjusted estimate and then widened, if needed, to contain the
    reported point estimate.
    """
    if n < 1:
        raise ValueError("n must be at least 1")
    if not 0.0 <= p <= 1.0:
        raise ValueError("p must lie in [0, 1]")
    if not 0.0 < level < 1.0:
        raise ValueError("level must lie strictly between 0 and 1")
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
    positive labels is not a measurement.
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
