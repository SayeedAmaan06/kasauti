"""Runs, audits and invariance blocks that have nothing in them say so instead of passing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from e2e_helpers import Toy, invoke

from kasauti.cli import NO_HOLDOUT_CASES
from kasauti.models import EXIT_ERROR, EXIT_OK


def _run(toy: Toy, out: Path, *extra: str):
    return invoke("run", "--config", str(toy.config), "--suite", "toy", "--out", str(out), *extra)


# --------------------------------------------------------------------------
# 9. kasauti run with zero outputs
# --------------------------------------------------------------------------


def test_run_on_an_empty_cases_file_is_an_error(toy: Toy, tmp_path: Path) -> None:
    (toy.root / "toy_cases.jsonl").write_text("", encoding="utf-8")
    result = _run(toy, tmp_path / "r.json")
    assert result.exit_code == EXIT_ERROR
    assert "no cases ran" in result.stderr
    assert not (tmp_path / "r.json").exists()


def test_run_on_a_holdout_split_with_no_holdout_cases_names_that(toy: Toy, tmp_path: Path) -> None:
    result = _run(toy, tmp_path / "r.json", "--split", "holdout")
    assert result.exit_code == EXIT_ERROR
    assert NO_HOLDOUT_CASES in result.stderr


def test_run_with_holdout_cases_still_works(toy: Toy, tmp_path: Path) -> None:
    path = toy.root / "toy_cases.jsonl"
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]
    rows[0]["split"] = "holdout"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    result = _run(toy, tmp_path / "r.json", "--split", "holdout")
    assert result.exit_code == EXIT_OK, result.stdout + result.stderr


# --------------------------------------------------------------------------
# 10. kasauti audit on nothing
# --------------------------------------------------------------------------


def _audit(toy: Toy, *extra: str):
    return invoke("audit", "--config", str(toy.config), "--suite", "toy", *extra)


def test_audit_with_every_recorded_output_errored_audits_nothing(toy: Toy, tmp_path: Path) -> None:
    assert _run(toy, tmp_path / "r.json").exit_code == EXIT_OK
    data = json.loads((tmp_path / "r.json").read_text("utf-8"))
    for out in data["outputs"]:
        out["output"], out["error"] = None, "boom"
    for score in data["scores"]:
        score["results"] = []
    (tmp_path / "r.json").write_text(json.dumps(data), encoding="utf-8")

    result = _audit(toy, "--run", str(tmp_path / "r.json"))

    assert result.exit_code == EXIT_ERROR
    assert "nothing could be audited" in result.stderr


def test_audit_with_no_cases_audits_nothing(toy: Toy, tmp_path: Path) -> None:
    assert _run(toy, tmp_path / "r.json").exit_code == EXIT_OK
    (toy.root / "toy_cases.jsonl").write_text("", encoding="utf-8")
    result = _audit(toy, "--run", str(tmp_path / "r.json"))
    assert result.exit_code == EXIT_ERROR
    assert "nothing could be audited" in result.stderr


def test_audit_says_when_a_gated_judge_metric_was_not_exercised(toy: Toy, tmp_path: Path) -> None:
    # Recorded before the judge is added: a judge run would need an API key.
    assert _run(toy, tmp_path / "r.json").exit_code == EXIT_OK
    (toy.root / "rubric.yaml").write_text(
        "name: r\nversion: 1\ncriteria:\n  - id: ok\n    question: Is it right?\n",
        encoding="utf-8",
    )
    suite = toy.suite()
    suite["checks"].append(
        {"check": "judge", "metric": "quality", "rubric": "rubric.yaml", "model": "m"}
    )
    suite["gate"]["metrics"]["quality"] = {"min": 0.8}
    toy.write_suite(suite)

    result = _audit(toy, "--run", str(tmp_path / "r.json"))

    assert "quality" in result.stdout
    assert "were not exercised" in result.stdout


# --------------------------------------------------------------------------
# 11. Invariance variants whose sources are not loaded
# --------------------------------------------------------------------------


def _variants(toy: Toy, sources: list[str]) -> None:
    rows = [
        {"id": f"{s}~pad", "input": {"a": 1, "b": 1, "op": "add"}, "derived_from": s}
        for s in sources
    ]
    text = "".join(json.dumps(r) + "\n" for r in rows)
    (toy.root / "toy_cases.inv.jsonl").write_text(text, encoding="utf-8", newline="\n")
    toy.edit(invariance={"cases": "toy_cases.inv.jsonl", "fields": ["answer"]})


def test_variants_of_unknown_sources_are_counted(toy: Toy, tmp_path: Path) -> None:
    _variants(toy, ["t001", "gone1", "gone2"])
    result = _run(toy, tmp_path / "r.json")
    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert "2 of 3 invariance case(s)" in result.stderr


def test_every_variant_dropped_is_a_config_error(toy: Toy, tmp_path: Path) -> None:
    _variants(toy, ["gone1", "gone2"])
    result = _run(toy, tmp_path / "r.json")
    assert result.exit_code == EXIT_ERROR
    assert "invariance" in result.stderr


@pytest.mark.parametrize("split", ["dev", "holdout"])
def test_variants_of_the_other_split_are_not_counted_as_dropped(
    toy: Toy, tmp_path: Path, split: str
) -> None:
    path = toy.root / "toy_cases.jsonl"
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line]
    rows[0]["split"] = "holdout"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    _variants(toy, [rows[0]["id"], rows[1]["id"]])
    result = _run(toy, tmp_path / "r.json", "--split", split)
    assert result.exit_code == EXIT_OK, result.stdout + result.stderr
    assert "invariance case(s)" not in result.stderr
