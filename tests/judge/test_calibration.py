"""Judge calibration, bias correction and the can-block rule."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from fakes import KeywordJudge, ScriptedClient

from kasauti.judge.calibration import (
    CalibrationError,
    Label,
    calibrate,
    corrected,
    judge_can_block,
    load_labels,
)
from kasauti.judge.rubric import Criterion, Rubric, rubric_hash
from kasauti.models import Calibration

RUBRIC = Rubric(
    name="r", version="1", criteria=(Criterion(id="refund", question="Mentions a refund?"),)
)
HASH = rubric_hash(RUBRIC)


def _cal(
    q0: float = 0.9,
    q1: float = 0.9,
    n0: int = 30,
    n1: int = 30,
    threshold: float = 1.0,
    **kw: str,
) -> Calibration:
    return Calibration(
        q0=q0,
        q1=q1,
        n0=n0,
        n1=n1,
        rubric_hash=kw.get("rubric_hash", HASH),
        model=kw.get("model", "gpt-4o"),
        threshold=threshold,
    )


# ---------------------------------------------------------------- judge_can_block


def test_calibrated_judge_can_block() -> None:
    assert judge_can_block(_cal(), HASH, "gpt-4o") is True


def test_missing_calibration_cannot_block() -> None:
    assert judge_can_block(None, HASH, "gpt-4o") is False


# Plan test: fewer than 50 labels cannot block.
def test_fewer_than_50_labels_cannot_block() -> None:
    assert judge_can_block(_cal(n0=25, n1=24), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(n0=25, n1=25), HASH, "gpt-4o") is True


# Plan test: a calibration with another rubric hash or model cannot block.
def test_other_rubric_hash_or_model_cannot_block() -> None:
    assert judge_can_block(_cal(rubric_hash="0" * 64), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(model="gpt-4o-mini"), HASH, "gpt-4o") is False


# Lead decision after A4's CONTRACT-REQUEST: both classes need real support.
def test_lopsided_labels_cannot_block() -> None:
    assert judge_can_block(_cal(n0=48, n1=2), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(n0=31, n1=19), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(n0=30, n1=20), HASH, "gpt-4o") is True


# Lead decision after A4's CONTRACT-REQUEST: a calibration covers one threshold.
def test_calibration_at_another_threshold_cannot_block() -> None:
    assert judge_can_block(_cal(), HASH, "gpt-4o", threshold=0.5) is False
    assert judge_can_block(_cal(threshold=0.5), HASH, "gpt-4o", threshold=0.5) is True
    assert judge_can_block(_cal(threshold=0.5), HASH, "gpt-4o") is False


def test_weak_judge_cannot_block() -> None:
    assert judge_can_block(_cal(q0=0.7, q1=0.79), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(q0=0.75, q1=0.75), HASH, "gpt-4o") is True


# ---------------------------------------------------------------- corrected


def test_corrected_point_estimate_is_rogan_gladen() -> None:
    est, low, high = corrected(0.71, 1000, _cal(q0=0.8, q1=0.9, n0=500, n1=500))

    assert est == pytest.approx((0.71 + 0.8 - 1) / (0.8 + 0.9 - 1))
    assert low < est < high


def test_corrected_is_clipped_to_unit_interval() -> None:
    cal = _cal(q0=0.8, q1=0.9, n0=100, n1=100)

    assert corrected(0.05, 100, cal)[0] == 0.0
    assert corrected(0.99, 100, cal)[0] == 1.0
    for value in corrected(0.99, 100, cal) + corrected(0.05, 100, cal):
        assert 0.0 <= value <= 1.0


def test_interval_widens_with_calibration_uncertainty() -> None:
    small = corrected(0.6, 500, _cal(q0=0.8, q1=0.9, n0=25, n1=25))
    large = corrected(0.6, 500, _cal(q0=0.8, q1=0.9, n0=2500, n1=2500))

    assert small[2] - small[1] > large[2] - large[1]


def test_higher_level_gives_a_wider_interval() -> None:
    cal = _cal(q0=0.8, q1=0.9, n0=100, n1=100)
    narrow = corrected(0.6, 200, cal, level=0.8)
    wide = corrected(0.6, 200, cal, level=0.99)

    assert wide[2] - wide[1] > narrow[2] - narrow[1]


def test_useless_judge_gives_the_full_interval() -> None:
    assert corrected(0.6, 200, _cal(q0=0.5, q1=0.5)) == (0.6, 0.0, 1.0)


@pytest.mark.parametrize(
    ("p", "n", "level", "message"),
    [(0.5, 0, 0.95, "n must"), (1.5, 10, 0.95, "p must"), (0.5, 10, 1.0, "level must")],
)
def test_corrected_rejects_bad_arguments(p: float, n: int, level: float, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        corrected(p, n, _cal(), level=level)


def _binomial(rng: random.Random, n: int, p: float) -> int:
    return sum(rng.random() < p for _ in range(n))


# Plan test: corrected recovers a true rate of 0.70 in about 95% of 2,000 simulations.
def test_corrected_interval_covers_the_true_rate_about_95_percent() -> None:
    rng = random.Random(20261130)
    theta, sens, spec = 0.70, 0.9, 0.8
    n_items, n_pos, n_neg, sims = 200, 100, 100, 2000
    p_yes = theta * sens + (1 - theta) * (1 - spec)
    covered = 0
    for _ in range(sims):
        p_hat = _binomial(rng, n_items, p_yes) / n_items
        q1_hat = _binomial(rng, n_pos, sens) / n_pos
        q0_hat = _binomial(rng, n_neg, spec) / n_neg
        cal = Calibration(q0=q0_hat, q1=q1_hat, n0=n_neg, n1=n_pos, rubric_hash=HASH, model="m")
        _, low, high = corrected(p_hat, n_items, cal)
        covered += low <= theta <= high

    assert 0.93 <= covered / sims <= 0.99


# ---------------------------------------------------------------- calibrate


async def test_calibrate_measures_sensitivity_and_specificity() -> None:
    labels = [
        Label(id="p1", output="full refund", human=True),
        Label(id="p2", output="refund issued", human=True),
        Label(id="p3", output="no money back", human=True),
        Label(id="p4", output="refund soon", human=True),
        Label(id="n1", output="nothing here", human=False),
        Label(id="n2", output="a refund maybe", human=False),
    ]

    cal = await calibrate(RUBRIC, labels, KeywordJudge(), "gpt-4o")

    assert cal.n1 == 4
    assert cal.n0 == 2
    assert cal.q1 == pytest.approx(0.75)
    assert cal.q0 == pytest.approx(0.5)
    assert cal.rubric_hash == HASH
    assert cal.model == "gpt-4o"


async def test_calibrate_needs_both_classes() -> None:
    labels = [Label(id="p1", output="refund", human=True)]

    with pytest.raises(ValueError, match="both"):
        await calibrate(RUBRIC, labels, KeywordJudge(), "gpt-4o")


async def test_calibrate_raises_when_the_judge_fails_on_a_label() -> None:
    labels = [
        Label(id="p1", output="refund", human=True),
        Label(id="n1", output="none", human=False),
    ]
    client = ScriptedClient(["junk"] * 4)

    with pytest.raises(CalibrationError, match="2 of 2"):
        await calibrate(RUBRIC, labels, client, "gpt-4o")


# ---------------------------------------------------------------- load_labels


def _csv(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "labels.csv"
    path.write_text(text, encoding="utf-8", newline="")
    return path


def test_load_labels_reads_the_csv(tmp_path: Path) -> None:
    path = _csv(
        tmp_path,
        'id,input,output,human\na,"q, one","full refund",yes\nb,,nothing,No\nc,,x,1\nd,,y,false\n',
    )

    labels = load_labels(path)

    assert labels[0] == Label(id="a", input="q, one", output="full refund", human=True)
    assert [lab.human for lab in labels] == [True, False, True, False]
    assert labels[1].input == ""


def test_load_labels_input_column_is_optional(tmp_path: Path) -> None:
    labels = load_labels(_csv(tmp_path, "id,output,human\na,text,y\n"))

    assert labels == [Label(id="a", output="text", human=True)]


def test_load_labels_rejects_bad_human_value(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="line 3"):
        load_labels(_csv(tmp_path, "id,output,human\na,t,yes\nb,t,maybe\n"))


def test_load_labels_rejects_missing_columns(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="human"):
        load_labels(_csv(tmp_path, "id,output\na,t\n"))


def test_load_labels_short_row_names_the_line_without_values(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="line 3") as info:
        load_labels(_csv(tmp_path, "id,output,human\na,t,yes\nSECRETVALUE\n"))

    assert "SECRETVALUE" not in str(info.value)


async def test_calibration_error_lists_at_most_five_ids() -> None:
    labels = [Label(id=f"id{i}", output="x", human=i % 2 == 0) for i in range(8)]

    with pytest.raises(CalibrationError, match="and 3 more") as info:
        await calibrate(RUBRIC, labels, ScriptedClient(["junk"] * 16), "gpt-4o")

    assert "id7" not in str(info.value)


def test_load_labels_rejects_duplicate_ids(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate"):
        load_labels(_csv(tmp_path, "id,output,human\na,t,yes\na,u,no\n"))
