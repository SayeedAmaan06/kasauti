"""Judge calibration, bias correction and the can-block rule."""

from __future__ import annotations

import json
import random
import re
import zlib
from pathlib import Path

import pytest
from fakes import KeywordJudge, ScriptedClient, verdicts_reply

from kasauti.judge.calibration import (
    CalibrationError,
    CalibrationFileError,
    calibrate,
    corrected,
    describe,
    judge_can_block,
    load_calibration,
    save_calibration,
    youden_interval,
)
from kasauti.judge.check import JudgeCheck
from kasauti.judge.labels import Label, LabelFileError, load_labels
from kasauti.judge.rubric import Criterion, Rubric, rubric_hash
from kasauti.models import Calibration, Case, CaseOutput, CheckSpec
from kasauti.util import canonical_json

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
    assert judge_can_block(_cal(n0=30, n1=20), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(n0=26, n1=24), HASH, "gpt-4o") is False
    assert judge_can_block(_cal(n0=75, n1=25), HASH, "gpt-4o") is True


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


LSEP = chr(0x2028)  # a JSON-legal character that str.splitlines breaks on
THETAS = (0.05, 0.25, 0.5, 0.75, 0.95)
COVERAGE_SIMS = 2000


def _cell_seed(*cell: float) -> int:
    """A distinct, stable seed per grid cell (``hash`` of a str is salted per process)."""
    return zlib.crc32(repr(cell).encode())


def _coverage(
    theta: float, n_items: int, sens: float, spec: float, n_cal: tuple[int, int]
) -> float:
    n0, n1 = n_cal
    rng = random.Random(_cell_seed(theta, n_items, sens, spec, n0, n1))
    p_yes = theta * sens + (1 - theta) * (1 - spec)
    covered = 0
    for _ in range(COVERAGE_SIMS):
        p_hat = _binomial(rng, n_items, p_yes) / n_items
        cal = Calibration(
            q0=_binomial(rng, n0, spec) / n0,
            q1=_binomial(rng, n1, sens) / n1,
            n0=n0,
            n1=n1,
            rubric_hash=HASH,
            model="m",
        )
        _, low, high = corrected(p_hat, n_items, cal)
        covered += low <= theta <= high
    return covered / COVERAGE_SIMS


# Review finding: one cell (0.70, n=200) said too little about small n and edge rates.
# The upper bound catches an interval that is uselessly wide.
@pytest.mark.parametrize(("sens", "spec"), [(0.9, 0.85), (0.8, 0.75)])
@pytest.mark.parametrize("n_items", [30, 50, 100])
def test_corrected_coverage_grid_holds_93_percent(n_items: int, sens: float, spec: float) -> None:
    for theta in THETAS:
        coverage = _coverage(theta, n_items, sens, spec, (50, 50))
        assert 0.93 <= coverage <= 0.99, f"theta={theta}: coverage {coverage:.3f}"


# At the smallest calibration the gate accepts (50 labels, 25 of each class) with J
# near 0.5, the interval under-covers at edge rates. Measured with these seeds: 0.9245
# to 0.9845 over the twelve cells, lowest at theta 0.05 or 0.95. The 0.91 floor sits
# about 2.5 Monte Carlo standard errors (0.006 at 2000 runs) below the lowest cell;
# ``corrected`` states the same limit.
@pytest.mark.parametrize(("sens", "spec"), [(0.9, 0.6), (0.6, 0.9)])
@pytest.mark.parametrize("n_items", [30, 100])
def test_corrected_coverage_at_the_smallest_blocking_calibration(
    n_items: int, sens: float, spec: float
) -> None:
    assert judge_can_block(_cal(q0=spec, q1=sens, n0=25, n1=25, rubric_hash=HASH), HASH, "gpt-4o")
    for theta in (0.05, 0.5, 0.95):
        coverage = _coverage(theta, n_items, sens, spec, (25, 25))
        assert 0.91 <= coverage <= 0.995, f"theta={theta}: coverage {coverage:.3f}"


def test_judge_useless_only_after_adjustment_gives_the_full_interval() -> None:
    # Raw J = 0.01 > 0, but q0 = 1.0 rests on one label: after the +2 adjustment
    # (q0 -> 2/3, q1 -> 11/1002) J is negative and nothing can be corrected.
    cal = _cal(q0=1.0, q1=0.01, n0=1, n1=1000)

    est, low, high = corrected(0.5, 100, cal)

    assert est == 1.0  # clip((0.5 + 0) / 0.01)
    assert (low, high) == (0.0, 1.0)


# ---------------------------------------------------------------- youden_interval


def test_youden_interval_brackets_the_point_estimate() -> None:
    cal = _cal(q0=0.9, q1=0.8, n0=100, n1=100)

    low, high = youden_interval(cal)

    assert low < 0.7 < high
    assert low >= -1.0
    assert high <= 1.0


def test_small_calibration_at_the_blocking_line_has_a_low_lower_bound() -> None:
    cal = _cal(q0=0.88, q1=0.64, n0=25, n1=25)

    low, high = youden_interval(cal)

    # The point estimate J = 0.52 meets the blocking rule; the evidence does not.
    assert judge_can_block(cal, HASH, "gpt-4o") is True
    assert low < 0.5 < high


@pytest.mark.parametrize(
    ("q0", "q1", "n0", "n1"), [(0.9, 0.6, 20, 30), (0.8, 0.8, 50, 50), (0.95, 0.7, 100, 40)]
)
def test_youden_interval_covers_the_true_j_at_least_95_percent(
    q0: float, q1: float, n0: int, n1: int
) -> None:
    rng = random.Random(_cell_seed(q0, q1, n0, n1))
    sims, covered = 2000, 0
    for _ in range(sims):
        cal = _cal(q0=_binomial(rng, n0, q0) / n0, q1=_binomial(rng, n1, q1) / n1, n0=n0, n1=n1)
        low, high = youden_interval(cal)
        covered += low <= q0 + q1 - 1 <= high
    assert covered / sims >= 0.95


def test_youden_interval_narrows_with_more_labels() -> None:
    small = youden_interval(_cal(n0=20, n1=20))
    large = youden_interval(_cal(n0=2000, n1=2000))

    assert small[1] - small[0] > large[1] - large[0]


def test_youden_interval_rejects_a_bad_level() -> None:
    with pytest.raises(ValueError, match="level"):
        youden_interval(_cal(), level=1.0)


def test_describe_reports_j_interval_and_class_counts() -> None:
    line = describe(_cal(q0=0.9, q1=0.6, n0=20, n1=30))

    assert "J = 0.50" in line
    low, high = youden_interval(_cal(q0=0.9, q1=0.6, n0=20, n1=30))
    assert f"interval {low:.2f} to {high:.2f}" in line
    assert "20 human-no" in line
    assert "30 human-yes" in line
    assert "threshold 1" in line


# ---------------------------------------------------------------- calibration files


def test_save_then_load_round_trips_with_lf_and_sorted_keys(tmp_path: Path) -> None:
    cal = _cal(q0=0.85, q1=0.9, n0=40, n1=60, threshold=0.5)
    path = tmp_path / "calibration.json"

    save_calibration(cal, path)

    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    keys = list(json.loads(raw))
    assert keys == sorted(keys)
    assert load_calibration(path) == cal


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[1, 2]",
        '{"q0": 0.9}',
        '{"q0": 1.5, "q1": 0.9, "n0": 30, "n1": 30, "rubric_hash": "h", "model": "m"}',
        '{"q0": 0.9, "q1": 0.9, "n0": -1, "n1": 30, "rubric_hash": "h", "model": "m"}',
        '{"q0": 0.9, "q1": 0.9, "n0": 30, "n1": 30, "rubric_hash": "h", "model": "m",'
        ' "threshold": 0}',
    ],
)
def test_bad_calibration_file_is_a_clear_error(tmp_path: Path, text: str) -> None:
    path = tmp_path / "cal.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(CalibrationFileError, match=r"cal\.json") as info:
        load_calibration(path)
    assert isinstance(info.value, ValueError)


@pytest.mark.parametrize(
    "text",
    [
        '{"q0": true, "q1": 0.9, "n0": 30, "n1": 30, "rubric_hash": "h", "model": "m"}',
        '{"q0": 0.9, "q1": 0.9, "n0": 30.0, "n1": 30, "rubric_hash": "h", "model": "m"}',
        '{"q0": 0.9, "q1": 0.9, "n0": 30, "n1": 30, "rubric_hash": "h", "model": "m",'
        ' "SECRETKEY": 1}',
        # q0 * n0 = 27.3: no count of labels gives that rate
        '{"q0": 0.91, "q1": 0.9, "n0": 30, "n1": 30, "rubric_hash": "h", "model": "m"}',
    ],
)
def test_calibration_file_is_validated_strictly_without_echo(tmp_path: Path, text: str) -> None:
    path = tmp_path / "cal.json"
    path.write_text(text, encoding="utf-8")

    with pytest.raises(CalibrationFileError, match=r"cal\.json") as info:
        load_calibration(path)
    assert "SECRETKEY" not in str(info.value)


def test_missing_calibration_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(CalibrationFileError, match=r"gone\.json: cannot read"):
        load_calibration(tmp_path / "gone.json")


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


TWO = Rubric(
    name="r2",
    version="1",
    criteria=(
        Criterion(id="refund", question="Mentions a refund?"),
        Criterion(id="sorry", question="Apologises?"),
    ),
)


async def test_calibrate_uses_and_records_the_threshold() -> None:
    labels = [
        Label(id="p1", output="refund only", human=True),
        Label(id="n1", output="nothing", human=False),
    ]

    strict = await calibrate(TWO, labels, KeywordJudge(), "gpt-4o")
    loose = await calibrate(TWO, labels, KeywordJudge(), "gpt-4o", threshold=0.5)

    assert strict.threshold == 1.0
    assert strict.q1 == 0.0  # one of two criteria is not a pass at 1.0
    assert loose.threshold == 0.5
    assert loose.q1 == 1.0
    assert (
        judge_can_block(
            loose.model_copy(update={"n0": 30, "n1": 30}), rubric_hash(TWO), "gpt-4o", threshold=0.5
        )
        is True
    )


async def test_calibrate_rejects_a_bad_threshold() -> None:
    labels = [Label(id="p", output="refund", human=True), Label(id="n", output="x", human=False)]

    with pytest.raises(ValueError, match="threshold"):
        await calibrate(RUBRIC, labels, KeywordJudge(), "gpt-4o", threshold=0.0)


async def test_json_labels_are_judged_exactly_as_judge_check_scores_them() -> None:
    output = {"reply": "refund sent", "items": [1, 2]}
    case_input = {"question": "where is my money?"}
    reply = verdicts_reply({"refund": (True, "refund")})
    via_label = ScriptedClient([reply, verdicts_reply({"refund": (False, "")})])
    labels = [
        Label(id="p", input=case_input, output=output, human=True),
        Label(id="n", output="nothing", human=False),
    ]
    await calibrate(RUBRIC, labels, via_label, "gpt-4o")

    via_check = ScriptedClient([reply])
    check = JudgeCheck(CheckSpec(check="judge"), client=via_check, rubric=RUBRIC, model="gpt-4o")
    await check.score(
        Case(id="c", input=case_input), CaseOutput(case_id="c", trial=0, output=output)
    )

    def strip_tokens(text: str) -> str:
        return re.sub(r"[0-9a-f]{32}", "TOKEN", text)

    label_user = next(c[2] for c in via_label.calls if "refund sent" in c[2])
    assert strip_tokens(label_user) == strip_tokens(via_check.calls[0][2])
    assert canonical_json(output) in label_user


def test_load_labels_reads_jsonl_with_json_values(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    rows = [
        {"id": "a", "input": {"q": 1}, "output": {"reply": "refund"}, "human": True},
        {"id": "b", "output": "plain", "human": False},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "\n", encoding="utf-8")

    labels = load_labels(path)

    assert labels[0] == Label(id="a", input={"q": 1}, output={"reply": "refund"}, human=True)
    assert labels[1] == Label(id="b", output="plain", human=False)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("not json", "line 1: not JSON"),
        ("[1]", "line 1: expected an object"),
        ('{"id": "a", "output": "x", "human": "yes"}', "line 1"),
        ('{"id": "a", "output": "SECRETVALUE"}', "line 1"),
    ],
)
def test_load_labels_jsonl_errors_name_the_line_not_the_values(
    tmp_path: Path, line: str, message: str
) -> None:
    path = tmp_path / "labels.jsonl"
    path.write_text(line + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=message) as info:
        load_labels(path)
    assert "SECRETVALUE" not in str(info.value)


def test_jsonl_unknown_key_is_not_echoed(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    path.write_text('{"id": "a", "output": "x", "human": true, "SECRETKEY": 1}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="line 1") as info:
        load_labels(path)
    assert "SECRETKEY" not in str(info.value)


def test_jsonl_line_separator_inside_a_string_is_not_a_line_break(tmp_path: Path) -> None:
    path = tmp_path / "labels.jsonl"
    row = {"id": "a", "output": "one" + LSEP + "two", "human": True}
    path.write_text(json.dumps(row, ensure_ascii=False) + "\r\n", encoding="utf-8")

    assert load_labels(path) == [Label(id="a", output="one" + LSEP + "two", human=True)]


def test_csv_with_a_huge_header_field_is_a_clear_error(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    path.write_text('"' + "x" * 200_000 + '",output,human\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"labels\.csv: line 1: malformed CSV"):
        load_labels(path)


def test_missing_label_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(LabelFileError, match=r"none\.csv: cannot read") as info:
        load_labels(tmp_path / "none.csv")
    assert isinstance(info.value, ValueError)


def test_non_utf8_label_file_is_a_clear_error(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    path.write_bytes(b"id,output,human\na,caf\xe9,yes\n")

    with pytest.raises(LabelFileError, match=r"labels\.csv: not UTF-8"):
        load_labels(path)


def test_label_csv_with_a_byte_order_mark_loads(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    path.write_bytes(b"\xef\xbb\xbfid,output,human\r\na,t,yes\r\n")

    assert load_labels(path) == [Label(id="a", output="t", human=True)]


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
