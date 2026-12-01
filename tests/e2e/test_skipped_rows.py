"""A skipped comparison shows no number that could read as a regression, end to end."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml
from e2e_helpers import invoke

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
# A signed change such as -0.2, -20.0% or -20 pp: what a regression looks like in a row.
SIGNED = re.compile(r"(?<![\w.])-\d")


def _config(tmp_path: Path) -> Path:
    data = yaml.safe_load((FIXTURES / "kasauti.yaml").read_text(encoding="utf-8"))
    suite = data["suites"][0]
    suite["cases"] = str(FIXTURES / "toy_cases.jsonl")
    # Far more shared units than the toy suite has: the comparison rule is skipped.
    suite["gate"] = {"min_shared_cases": 1000, "metrics": {"answer": {"max_drop": 0.05}}}
    config = tmp_path / "kasauti.yaml"
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    return config


def _skipped_cmp(tmp_path: Path) -> Path:
    cmp = tmp_path / "cmp.json"
    result = invoke(
        "compare",
        "--config",
        str(_config(tmp_path)),
        "--base",
        str(FIXTURES / "runs" / "base.json"),
        "--head",
        str(FIXTURES / "runs" / "head_regressed.json"),
        "--out",
        str(cmp),
    )
    assert result.exit_code == 0, result.stderr
    return cmp


def test_the_skipped_metric_carries_no_interval_or_detectable_drop(tmp_path: Path) -> None:
    data = json.loads(_skipped_cmp(tmp_path).read_text(encoding="utf-8"))
    answer = next(d for d in data["comparison"]["deltas"] if d["metric"] == "answer")

    assert answer["skipped_reason"].startswith("only ")
    assert answer["n"] > 0
    assert answer["low"] is None
    assert answer["high"] is None
    assert answer["detectable_drop"] is None


def test_terminal_and_markdown_rows_of_a_skipped_metric_show_no_change(tmp_path: Path) -> None:
    cmp = _skipped_cmp(tmp_path)

    gate = invoke("gate", "--comparison", str(cmp))
    md = invoke("report", "--comparison", str(cmp), "--format", "md")

    assert gate.exit_code == 0, gate.stdout
    terminal_rows = [
        ln.strip() for ln in gate.stdout.splitlines() if ln.strip().startswith("answer (")
    ]
    md_rows = [line for line in md.stdout.splitlines() if line.startswith("| answer")]
    assert terminal_rows
    assert md_rows
    for row in terminal_rows + md_rows:
        assert "skipped" in row
        assert "n/a" in row
        assert not SIGNED.search(row), row
