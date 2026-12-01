"""check_config on the reliability floors min_pass_k and min_consistency."""

from __future__ import annotations

from pathlib import Path

import pytest

from kasauti.config import check_config
from kasauti.models import KasautiConfig


def _config(rule: dict[str, float], *, metric: str = "answer", trials: int = 3) -> KasautiConfig:
    return KasautiConfig.model_validate(
        {
            "suites": [
                {
                    "name": "s",
                    "target": {"type": "command", "run": "{python} t.py"},
                    "cases": "cases.jsonl",
                    "trials": trials,
                    "checks": [{"check": "equals", "field": "answer", "metric": "answer"}],
                    "gate": {"metrics": {metric: rule}},
                }
            ]
        }
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "cases.jsonl").write_bytes(b'{"id": "a", "input": {}}\n')
    return tmp_path


@pytest.mark.parametrize("key", ["min_pass_k", "min_consistency"])
def test_floor_with_several_trials_is_fine(root: Path, key: str) -> None:
    assert check_config(_config({key: 0.9}), root) == []


@pytest.mark.parametrize("key", ["min_pass_k", "min_consistency"])
def test_floor_with_one_trial_is_a_problem(root: Path, key: str) -> None:
    problems = check_config(_config({key: 0.9}, trials=1), root)
    assert len(problems) == 1
    assert key in problems[0]
    assert "trials" in problems[0]
    assert problems[0].startswith("suite 's': ")


@pytest.mark.parametrize("key", ["min_pass_k", "min_consistency"])
@pytest.mark.parametrize("value", [-0.1, 1.5])
def test_floor_outside_zero_one_is_a_problem(root: Path, key: str, value: float) -> None:
    problems = check_config(_config({key: value}), root)
    assert len(problems) == 1
    assert key in problems[0]
    assert "between 0 and 1" in problems[0]


@pytest.mark.parametrize("value", [0.0, 1.0])
def test_floor_at_the_bounds_is_fine(root: Path, value: float) -> None:
    assert check_config(_config({"min_pass_k": value, "min_consistency": value}), root) == []


@pytest.mark.parametrize("metric", ["cost_usd", "latency_ms"])
@pytest.mark.parametrize("key", ["min_pass_k", "min_consistency"])
def test_floor_on_a_derived_metric_is_a_problem(root: Path, metric: str, key: str) -> None:
    problems = check_config(_config({key: 0.9}, metric=metric), root)
    assert len(problems) == 1
    assert key in problems[0]
    assert metric in problems[0]


def test_every_problem_is_reported_together(root: Path) -> None:
    problems = check_config(_config({"min_pass_k": 2.0}, metric="cost_usd", trials=1), root)
    assert len(problems) == 3
