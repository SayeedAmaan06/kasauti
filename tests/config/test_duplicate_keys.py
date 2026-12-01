"""A repeated key in kasauti.yaml, a rubric or a case line is an error, never last-wins."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from kasauti.config import ConfigError, check_config, duplicate_keys, load_config
from kasauti.loader import CaseFileError, load_cases

TOP = """\
schema_version: 1
suites:
  - name: s
    target: {type: command, run: "python t.py"}
    cases: cases.jsonl
    checks:
      - {check: equals, field: answer, metric: answer}
    gate:
      metrics:
        answer: {min: 0.9}
    checks:
      - {check: equals, field: other}
"""


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _project(tmp_path: Path, text: str) -> Path:
    _write(tmp_path / "cases.jsonl", '{"id": "a", "input": {}}\n')
    return _write(tmp_path / "kasauti.yaml", text)


def test_duplicate_suite_key_names_both_lines(tmp_path: Path) -> None:
    path = _project(tmp_path, TOP)
    with pytest.raises(ConfigError) as info:
        load_config(path)
    message = str(info.value)
    assert f"{path}:11: duplicate key 'checks'" in message
    assert f"{path}:6" in message


def test_duplicate_key_at_any_depth(tmp_path: Path) -> None:
    text = TOP.replace("    checks:\n      - {check: equals, field: other}\n", "").replace(
        "answer: {min: 0.9}", "answer: {min: 0.9, min: 0.5}"
    )
    path = _project(tmp_path, text)
    with pytest.raises(ConfigError, match=r"duplicate key 'min'"):
        load_config(path)


def test_duplicate_top_level_key(tmp_path: Path) -> None:
    text = TOP.replace("    checks:\n      - {check: equals, field: other}\n", "")
    path = _project(tmp_path, text + "schema_version: 1\n")
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert f"{path}:11: duplicate key 'schema_version'" in str(info.value)
    assert f"{path}:1" in str(info.value)


def test_every_duplicate_is_reported(tmp_path: Path) -> None:
    text = TOP.replace("answer: {min: 0.9}", "answer: {min: 0.9}\n        answer: {min: 0.1}")
    path = _project(tmp_path, text)
    with pytest.raises(ConfigError) as info:
        load_config(path)
    assert "duplicate key 'answer'" in str(info.value)
    assert "duplicate key 'checks'" in str(info.value)


def test_same_key_in_sibling_mappings_is_fine(tmp_path: Path) -> None:
    text = TOP.replace("    checks:\n      - {check: equals, field: other}\n", "")
    config = load_config(_project(tmp_path, text))
    assert config.suites[0].checks[0].field == "answer"


def test_recursive_and_shared_anchors_terminate_and_report_once() -> None:
    node = yaml.compose("a: &x\n  b: *x\n", Loader=yaml.SafeLoader)
    assert node is not None
    assert duplicate_keys(node) == []
    text = "base: &d {k: 1, k: 2}\nx: *d\ny: *d\nz: [*d, *d]\n"
    shared = yaml.compose(text, Loader=yaml.SafeLoader)
    assert shared is not None
    assert duplicate_keys(shared) == [("k", 1, 1)]


def test_keys_compare_by_resolved_type_and_merge_keys_are_allowed() -> None:
    node = yaml.compose("1: a\n'1': b\n", Loader=yaml.SafeLoader)
    assert node is not None
    assert duplicate_keys(node) == []
    merged = yaml.compose(
        "a: &a {x: 1}\nb: &b {y: 1}\nc:\n  <<: *a\n  <<: *b\n", Loader=yaml.SafeLoader
    )
    assert merged is not None
    assert duplicate_keys(merged) == []


def test_duplicate_inside_a_mapping_key_is_found() -> None:
    node = yaml.compose("? {a: 1, a: 2}\n: v\n", Loader=yaml.SafeLoader)
    assert node is not None
    assert [k for k, _, _ in duplicate_keys(node)] == ["a"]


def test_check_config_skips_a_rubric_outside_the_project(tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _write(tmp_path / "outside.yaml", RUBRIC_DUP)
    text = TOP.replace("    checks:\n      - {check: equals, field: other}\n", "").replace(
        "- {check: equals, field: answer, metric: answer}",
        "- {check: judge, metric: answer, rubric: ../outside.yaml, model: m}",
    )
    config = load_config(_project(project, text))
    assert check_config(config, project) == []


def test_duplicate_keys_helper_returns_key_and_both_lines() -> None:
    node = yaml.compose("a: 1\nb:\n  c: 1\n  c: 2\na: 3\n", Loader=yaml.SafeLoader)
    assert node is not None
    assert duplicate_keys(node) == [("c", 3, 4), ("a", 1, 5)]


RUBRIC_DUP = """\
name: r
version: 1
criteria:
  - id: one
    question: Is it right?
version: 2
"""


def test_check_config_reports_a_duplicate_key_in_a_rubric(tmp_path: Path) -> None:
    rubric = _write(tmp_path / "rubric.yaml", RUBRIC_DUP)
    text = TOP.replace("    checks:\n      - {check: equals, field: other}\n", "").replace(
        "- {check: equals, field: answer, metric: answer}",
        "- {check: judge, metric: answer, rubric: rubric.yaml, model: m}",
    )
    config = load_config(_project(tmp_path, text))
    problems = check_config(config, tmp_path)
    assert any(f"{rubric}:6: duplicate key 'version'" in p and f"{rubric}:2" in p for p in problems)


def test_check_config_ignores_a_clean_or_missing_rubric(tmp_path: Path) -> None:
    text = TOP.replace("    checks:\n      - {check: equals, field: other}\n", "").replace(
        "- {check: equals, field: answer, metric: answer}",
        "- {check: judge, metric: answer, rubric: rubric.yaml, model: m}",
    )
    config = load_config(_project(tmp_path, text))
    assert check_config(config, tmp_path) == []  # a missing rubric is reported by validate
    _write(tmp_path / "rubric.yaml", RUBRIC_DUP.replace("version: 2\n", ""))
    assert check_config(config, tmp_path) == []
    _write(tmp_path / "rubric.yaml", "a: [\n")
    assert check_config(config, tmp_path) == []  # bad YAML is load_rubric's to report


def test_case_line_with_duplicate_json_key_is_rejected(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "cases.jsonl",
        '{"id": "a", "input": {}}\n{"id": "b", "input": {"q": "secret", "q": "x"}}\n',
    )
    with pytest.raises(CaseFileError) as info:
        load_cases(path)
    message = str(info.value)
    assert f"{path}:2: duplicate key" in message
    assert "secret" not in message


def test_case_line_with_duplicate_top_level_key_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path / "cases.jsonl", '{"id": "a", "id": "b", "input": {}}\n')
    with pytest.raises(CaseFileError, match=r":1: duplicate key 'id'"):
        load_cases(path)
