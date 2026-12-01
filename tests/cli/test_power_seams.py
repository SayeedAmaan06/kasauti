"""``kasauti power`` prints the detectable drop the gate itself would print."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from typer.testing import CliRunner

from kasauti.cli import app
from kasauti.compare import planned_detectable_drop
from kasauti.models import GateSpec

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
RUBRIC = "name: r\nversion: 1\ncriteria:\n  - id: right\n    question: Is it right?\n"


def _config(tmp_path: Path, *, judge: bool = False) -> tuple[Path, dict[str, object]]:
    suite = yaml.safe_load((FIXTURES / "kasauti.yaml").read_text(encoding="utf-8"))["suites"][0]
    suite["cases"] = str(FIXTURES / "toy_cases.jsonl")
    suite["fingerprint"] = []
    gate: dict[str, object] = {"metrics": {"answer": {"max_drop": 0.05}}}
    if judge:
        (tmp_path / "rubric.yaml").write_text(RUBRIC, encoding="utf-8")
        suite["checks"].append(
            {"check": "judge", "metric": "judged", "rubric": "rubric.yaml", "model": "judge-m"}
        )
        gate = {"metrics": {"answer": {"max_drop": 0.05}, "judged": {"max_drop": 0.1}}}
    suite["gate"] = gate
    config = tmp_path / "kasauti.yaml"
    config.write_text(yaml.safe_dump({"suites": [suite]}), encoding="utf-8")
    return config, gate


def _invoke(config: Path) -> str:
    result = CliRunner().invoke(app, ["power", "--config", str(config), "--suite", "toy"])
    assert result.exit_code == 0, result.stderr
    return result.stdout


def test_power_prints_the_planned_detectable_drop_of_compare(tmp_path: Path) -> None:
    config, gate_data = _config(tmp_path)
    out = _invoke(config)
    units = int(re.search(r"answer: (\d+) unit", out).group(1))  # type: ignore[union-attr]
    gate = GateSpec.model_validate(gate_data)

    for discordance, shown in re.findall(
        r"discordance ([0-9.]+): smallest detectable drop (\S+)", out
    ):
        want = planned_detectable_drop(units, float(discordance), gate, "answer")
        assert shown == ("none:" if want is None else f"{want:.3f}")
    assert "max_drop 0.05" in out


def test_power_names_the_judge_rule_for_a_judge_metric(tmp_path: Path) -> None:
    config, _ = _config(tmp_path, judge=True)
    out = _invoke(config)

    judged = out[out.index("judged:") :]
    assert "max_drop 0.1" in judged
    assert "capped at warn" in judged
    assert "capped at warn" not in out[: out.index("judged:")]
