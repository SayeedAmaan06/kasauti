"""Tests for the Wave 1 review fixes in kasauti.config and kasauti.loader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kasauti.config import ConfigError, check_config, load_config, unchecked_safety_cases
from kasauti.loader import CaseFileError, fingerprint, load_cases, load_invariance_cases
from kasauti.models import Case, CaseOutput, CheckResult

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

INVARIANCE = """\
    invariance:
      cases: cases.inv.jsonl
      fields: [answer]
"""


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _project(tmp_path: Path, yaml_text: str = BASE) -> Path:
    _write(tmp_path / "cases.jsonl", '{"id": "a", "input": {}}\n')
    _write(tmp_path / "cases.inv.jsonl", '{"id": "a~x", "input": {}, "derived_from": "a"}\n')
    _write(tmp_path / "t.py", "print(1)\n")
    return _write(tmp_path / "kasauti.yaml", yaml_text)


def _problems(tmp_path: Path, yaml_text: str) -> list[str]:
    path = _project(tmp_path, yaml_text)
    return check_config(load_config(path), tmp_path)


# --- item 1: the invariance metric and block -----------------------------------


GATED_INVARIANCE = BASE.replace(
    "        answer: {min: 0.9, max_drop: 0.05}\n",
    "        answer: {min: 0.9, max_drop: 0.05}\n        invariance: {min: 0.95}\n",
)


def test_gated_invariance_with_block_is_allowed(tmp_path: Path) -> None:
    assert _problems(tmp_path, GATED_INVARIANCE + INVARIANCE) == []


def test_gated_invariance_without_block_is_a_problem(tmp_path: Path) -> None:
    problems = _problems(tmp_path, GATED_INVARIANCE)
    assert len(problems) == 1
    assert "invariance" in problems[0]
    assert "no 'invariance' block" in problems[0]


def test_missing_invariance_cases_file_is_a_problem(tmp_path: Path) -> None:
    text = BASE + INVARIANCE.replace("cases.inv.jsonl", "nope.jsonl")
    problems = _problems(tmp_path, text)
    assert problems == ["suite 's': invariance cases file 'nope.jsonl' not found"]


def test_empty_invariance_fields_is_a_problem(tmp_path: Path) -> None:
    text = BASE + INVARIANCE.replace("[answer]", "[]")
    problems = _problems(tmp_path, text)
    assert problems == ["suite 's': invariance.fields is empty: name at least one output path"]


@pytest.mark.parametrize(
    "name", ["OPENAI_API_KEY", "gh_token", "MySecret", "DB_PASSWORD", "aws_credentials"]
)
def test_secret_looking_fingerprint_env_is_a_problem(tmp_path: Path, name: str) -> None:
    text = BASE.replace(
        'fingerprint: ["t.py"]', f'fingerprint: ["t.py"]\n    fingerprint_env: [{name}]'
    )
    problems = _problems(tmp_path, text)
    assert len(problems) == 1
    assert repr(name) in problems[0]
    assert "secret" in problems[0]


def test_plain_fingerprint_env_is_fine(tmp_path: Path) -> None:
    text = BASE.replace(
        'fingerprint: ["t.py"]', 'fingerprint: ["t.py"]\n    fingerprint_env: [MODEL_NAME]'
    )
    assert _problems(tmp_path, text) == []


# --- item 2: an empty fingerprint ----------------------------------------------


def test_empty_fingerprint_is_not_flagged(tmp_path: Path) -> None:
    text = BASE.replace('fingerprint: ["t.py"]', "fingerprint: []")
    assert _problems(tmp_path, text) == []


def test_fingerprint_doc_says_empty_globs_do_not_identify_a_target() -> None:
    doc = fingerprint.__doc__ or ""
    assert "does not identify a target" in doc


# --- item 3: load_cases line splitting, BOM, recursion -------------------------


def test_raw_line_separator_inside_a_string_stays_on_its_line(tmp_path: Path) -> None:
    line = json.dumps({"id": "a", "input": {"q": "x\u2028y\u0085z\x0c"}}, ensure_ascii=False)
    path = tmp_path / "c.jsonl"
    path.write_bytes((line + "\n").encode("utf-8"))
    cases = load_cases(path)
    assert cases[0].input["q"] == "x\u2028y\u0085z\x0c"


def test_crlf_line_endings_are_read(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.jsonl", '{"id": "a", "input": {}}\r\n{"id": "b", "input": {}}\r\n')
    assert [c.id for c in load_cases(path)] == ["a", "b"]


def test_utf8_bom_is_skipped(tmp_path: Path) -> None:
    path = tmp_path / "c.jsonl"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"id": "a", "input": {}}\n')
    assert [c.id for c in load_cases(path)] == ["a"]


def test_deeply_nested_line_raises_case_file_error(tmp_path: Path) -> None:
    deep = "[" * 100_000 + "]" * 100_000
    path = _write(tmp_path / "c.jsonl", '{"id": "a", "input": {}}\n' + deep + "\n")
    with pytest.raises(CaseFileError, match=r":2: .*nested"):
        load_cases(path)


# --- item 4: load_config read errors -------------------------------------------


def test_config_that_is_a_directory_is_a_config_error(tmp_path: Path) -> None:
    folder = tmp_path / "kasauti.yaml"
    folder.mkdir()
    with pytest.raises(ConfigError, match=r"kasauti\.yaml"):
        load_config(folder)


def test_unreadable_config_is_a_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _project(tmp_path)

    def deny(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_text", deny)
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(path)


def test_utf16_config_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "kasauti.yaml"
    path.write_bytes(BASE.encode("utf-16"))
    with pytest.raises(ConfigError, match="UTF-8") as info:
        load_config(path)
    assert str(path) in str(info.value)


def test_config_with_bom_loads(tmp_path: Path) -> None:
    path = _project(tmp_path)
    path.write_bytes(b"\xef\xbb\xbf" + BASE.encode("utf-8"))
    assert load_config(path).suites[0].name == "s"


# --- item 5: load_invariance_cases ---------------------------------------------


def _sources() -> list[Case]:
    return [Case(id="a", input={}), Case(id="b", input={}, tier="safety")]


def test_invariance_cases_keep_only_loaded_sources_and_force_quality(tmp_path: Path) -> None:
    rows = [
        {"id": "a~x", "input": {}, "derived_from": "a", "tier": "safety", "split": "holdout"},
        {"id": "b~x", "input": {}, "derived_from": "b"},
        {"id": "c~x", "input": {}, "derived_from": "c"},
    ]
    path = _write(tmp_path / "inv.jsonl", "".join(json.dumps(r) + "\n" for r in rows))
    derived = load_invariance_cases(path, _sources())
    assert [c.id for c in derived] == ["a~x", "b~x"]
    assert all(c.tier == "quality" for c in derived)


def test_invariance_case_colliding_with_source_id_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path / "inv.jsonl", '{"id": "a", "input": {}, "derived_from": "b"}\n')
    with pytest.raises(CaseFileError, match="collides"):
        load_invariance_cases(path, _sources())


def test_invariance_case_without_derived_from_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path / "inv.jsonl", '{"id": "a~x", "input": {}}\n')
    with pytest.raises(CaseFileError, match="derived_from"):
        load_invariance_cases(path, _sources())


# --- item 6: unchecked_safety_cases --------------------------------------------


class _TagCheck:
    metric = "m"

    def __init__(self, tag: str) -> None:
        self.name = f"tag:{tag}"
        self.tag = tag

    def applies(self, case: Case) -> bool:
        return self.tag in case.tags

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        return CheckResult(check=self.name, metric=self.metric, score=1.0, passed=True)


def test_unchecked_safety_cases_lists_only_safety_cases_no_check_applies_to() -> None:
    cases = [
        Case(id="q", input={}),
        Case(id="s1", input={}, tier="safety", tags=["pii"]),
        Case(id="s2", input={}, tier="safety", tags=["other"]),
    ]
    assert unchecked_safety_cases(cases, [_TagCheck("pii")]) == ["s2"]
    assert unchecked_safety_cases(cases, []) == ["s1", "s2"]


@pytest.mark.parametrize(
    "name",
    [
        "EXTRACTION_MAX_OUTPUT_TOKENS",
        "MAX_TOKENS",
        "TOKENS_PER_CALL",
        "KEYBOARD_LAYOUT",
        "MODEL_NAME",
    ],
)
def test_a_setting_that_only_mentions_tokens_is_not_a_secret(tmp_path: Path, name: str) -> None:
    from kasauti.config import _looks_like_a_secret

    assert _looks_like_a_secret(name) is False


@pytest.mark.parametrize(
    "name", ["GEMINI_API_KEY", "GITHUB_TOKEN", "DB_PASSWORD", "OPENAIKEY", "api_keys", "MY_SECRET"]
)
def test_credential_names_are_still_recognised(name: str) -> None:
    from kasauti.config import _looks_like_a_secret

    assert _looks_like_a_secret(name) is True
