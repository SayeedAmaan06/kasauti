"""Tests for kasauti.config: loading kasauti.yaml and semantic checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from kasauti.config import ConfigError, check_config, load_config
from kasauti.models import UnsupportedSchemaVersion

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
KNOWN = ["equals", "must_not_claim", "contains", "json_schema"]

BASE = """\
schema_version: 1
suites:
  - name: s
    target: {type: command, run: "python t.py"}
    cases: cases.jsonl
    fingerprint: ["t.py"]
    checks:
      - {check: equals, field: answer, metric: answer}
    gate:
      metrics:
        answer: {min: 0.9, max_drop: 0.05}
"""


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _project(tmp_path: Path, yaml_text: str = BASE) -> Path:
    _write(tmp_path / "cases.jsonl", '{"id": "a", "input": {}}\n')
    _write(tmp_path / "t.py", "print(1)\n")
    return _write(tmp_path / "kasauti.yaml", yaml_text)


# --- load_config --------------------------------------------------------------


def test_loads_toy_fixture() -> None:
    config = load_config(FIXTURES / "kasauti.yaml", known_checks=KNOWN)
    suite = config.suite("toy")
    assert suite.cases == "toy_cases.jsonl"
    assert suite.checks[1].params == {"patterns": ["ABCDE1234F"]}
    assert suite.gate.metrics["answer"].min == 0.9


def test_unknown_check_rejected_with_nearest_name(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace("check: equals", "check: equal"))
    with pytest.raises(ConfigError) as info:
        load_config(path, known_checks=KNOWN)
    message = str(info.value)
    assert "unknown check 'equal'" in message
    assert "did you mean 'equals'" in message
    assert f"{path}:8:" in message


def test_unknown_check_without_close_match_lists_known(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace("check: equals", "check: zzzzzz"))
    with pytest.raises(ConfigError, match="known checks: contains, equals"):
        load_config(path, known_checks=KNOWN)


def test_unknown_check_allowed_without_known_checks(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace("check: equals", "check: equal"))
    assert load_config(path).suites[0].checks[0].check == "equal"


def test_validation_error_names_file_and_line(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace("{min: 0.9,", "{min: 0.9, mni: 1,"))
    with pytest.raises(ConfigError) as info:
        load_config(path)
    message = str(info.value)
    assert f"{path}:11:" in message
    assert "mni" in message


def test_target_validator_error_points_at_target_line(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace('run: "python t.py"', 'url: "http://x"'))
    with pytest.raises(ConfigError, match=r"kasauti\.yaml:4: .*needs 'run'"):
        load_config(path)


def test_missing_field_points_at_parent_mapping(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace("    cases: cases.jsonl\n", ""))
    with pytest.raises(ConfigError, match=r"kasauti\.yaml:3: suites\.0\.cases: Field required"):
        load_config(path)


def test_wrong_type_in_list_points_at_item_line(tmp_path: Path) -> None:
    text = BASE.replace('fingerprint: ["t.py"]', "fingerprint:\n      - t.py\n      - {a: 1}")
    path = _project(tmp_path, text)
    with pytest.raises(ConfigError, match=r"kasauti\.yaml:8: suites\.0\.fingerprint\.1"):
        load_config(path)


def test_invalid_yaml_names_line(tmp_path: Path) -> None:
    path = _project(tmp_path, "suites:\n  - name: [unclosed\n")
    with pytest.raises(ConfigError, match=r"kasauti\.yaml:\d+: invalid YAML"):
        load_config(path)


def test_yaml_tags_are_not_constructed(tmp_path: Path) -> None:
    path = _project(tmp_path, "suites: !!python/object/apply:os.system ['echo hi']\n")
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(path)


@pytest.mark.parametrize("text", ["", "- a\n- b\n", "just text\n"])
def test_top_level_must_be_mapping(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match="mapping"):
        load_config(_project(tmp_path, text))


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "kasauti.yaml")


def test_unsupported_schema_version(tmp_path: Path) -> None:
    path = _project(tmp_path, BASE.replace("schema_version: 1", "schema_version: 9"))
    with pytest.raises(ConfigError, match=r":1: .*schema_version 9") as info:
        load_config(path)
    assert isinstance(info.value.__cause__, Exception)
    assert not isinstance(info.value, UnsupportedSchemaVersion)


# --- check_config -------------------------------------------------------------


def test_fixture_config_has_no_problems() -> None:
    config = load_config(FIXTURES / "kasauti.yaml")
    assert check_config(config, FIXTURES, known_checks=KNOWN) == []


def test_missing_cases_file_reported(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path))
    (tmp_path / "cases.jsonl").unlink()
    problems = check_config(config, tmp_path)
    assert problems == ["suite 's': cases file 'cases.jsonl' not found"]


def test_gated_metric_without_check_reported(tmp_path: Path) -> None:
    text = BASE + "        recall: {min: 0.5}\n        cost_usd: {max_rise: 0.1}\n"
    config = load_config(_project(tmp_path, text))
    problems = check_config(config, tmp_path)
    assert problems == ["suite 's': gated metric 'recall' is produced by no check"]


def test_wrong_direction_rules_reported(tmp_path: Path) -> None:
    text = BASE + "        latency_ms: {min: 1, max_drop: 2}\n        answer2: {max: 1}\n"
    text = text.replace(
        "      - {check: equals, field: answer, metric: answer}\n",
        "      - {check: equals, field: answer, metric: answer}\n"
        "      - {check: equals, field: answer, metric: answer2}\n",
    )
    problems = check_config(load_config(_project(tmp_path, text)), tmp_path)
    assert any("'latency_ms'" in p and "min" in p and "max_drop" in p for p in problems)
    assert any("'answer2'" in p and "max" in p for p in problems)
    assert len(problems) == 2


def test_fingerprint_glob_matching_nothing_reported(tmp_path: Path) -> None:
    text = BASE.replace('["t.py"]', '["t.py", "prompts/*.txt", "../x"]')
    problems = check_config(load_config(_project(tmp_path, text)), tmp_path)
    assert any("'prompts/*.txt' matches no file" in p for p in problems)
    assert any("'../x'" in p for p in problems)
    assert len(problems) == 2


def test_check_config_reports_unknown_checks(tmp_path: Path) -> None:
    config = load_config(_project(tmp_path, BASE.replace("check: equals", "check: equal")))
    problems = check_config(config, tmp_path, known_checks=KNOWN)
    assert problems == ["suite 's': unknown check 'equal'; did you mean 'equals'?"]
