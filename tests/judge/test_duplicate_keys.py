"""Judge files refuse a repeated key, naming the file and key, never a value."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kasauti.judge.calibration import CalibrationFileError, load_calibration
from kasauti.judge.labels import load_labels
from kasauti.judge.rubric import load_rubric

SECRET = "s3cret-value-never-shown"


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_rubric_refuses_a_repeated_top_level_key(tmp_path: Path) -> None:
    text = f"name: one\nversion: 1\nname: {SECRET}\ncriteria:\n  - id: a\n    question: q?\n"
    path = _write(tmp_path / "r.yaml", text)
    with pytest.raises(ValueError, match="duplicate key") as info:
        load_rubric(path)
    message = str(info.value)
    assert "r.yaml" in message
    assert "'name'" in message
    assert "r.yaml:3:" in message
    assert "first at line 1" in message
    assert SECRET not in message


def test_rubric_refuses_a_repeated_key_inside_a_criterion(tmp_path: Path) -> None:
    text = f"name: n\nversion: 1\ncriteria:\n  - id: a\n    question: q?\n    question: {SECRET}\n"
    with pytest.raises(ValueError, match="'question'") as info:
        load_rubric(_write(tmp_path / "r.yaml", text))
    assert ":6:" in str(info.value)
    assert SECRET not in str(info.value)


def test_jsonl_label_refuses_a_repeated_key(tmp_path: Path) -> None:
    good = json.dumps({"id": "a", "output": "x", "human": True})
    bad = f'{{"id": "b", "output": "x", "human": true, "human": false, "x": "{SECRET}"}}'
    path = _write(tmp_path / "labels.jsonl", f"{good}\n{bad}\n")
    with pytest.raises(ValueError, match="duplicate key 'human'") as info:
        load_labels(path)
    message = str(info.value)
    assert "labels.jsonl" in message
    assert "line 2" in message
    assert SECRET not in message


def test_jsonl_label_does_not_name_a_data_key(tmp_path: Path) -> None:
    raw = f'{{"id": "a", "output": {{"{SECRET}": 1, "{SECRET}": 2}}, "human": true}}'
    with pytest.raises(ValueError, match="duplicate key") as info:
        load_labels(_write(tmp_path / "labels.jsonl", raw + "\n"))
    assert SECRET not in str(info.value)
    assert "line 1" in str(info.value)


def test_csv_refuses_a_repeated_header_column(tmp_path: Path) -> None:
    path = _write(tmp_path / "labels.csv", f"id,output,human,output\na,x,yes,{SECRET}\n")
    with pytest.raises(ValueError, match="duplicate column 'output'") as info:
        load_labels(path)
    message = str(info.value)
    assert "labels.csv" in message
    assert "line 1" in message
    assert SECRET not in message


def test_calibration_refuses_a_repeated_key(tmp_path: Path) -> None:
    text = (
        '{"q0": 1.0, "q1": 1.0, "n0": 30, "n1": 30, "n1": 99, "rubric_hash": "h",'
        f' "model": "{SECRET}", "threshold": 1.0}}'
    )
    with pytest.raises(CalibrationFileError, match="duplicate key 'n1'") as info:
        load_calibration(_write(tmp_path / "cal.json", text))
    assert "cal.json" in str(info.value)
    assert SECRET not in str(info.value)
