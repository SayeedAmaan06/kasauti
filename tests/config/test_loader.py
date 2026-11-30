"""Tests for kasauti.loader: cases files, cases hash and target fingerprint."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kasauti.loader import CaseFileError, cases_hash, fingerprint, load_cases

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


def _line(case_id: str, **extra: object) -> str:
    return json.dumps({"id": case_id, "input": {"q": case_id}, **extra})


# --- load_cases -------------------------------------------------------------


def test_loads_toy_fixture() -> None:
    cases = load_cases(FIXTURES / "toy_cases.jsonl")
    assert len(cases) == 42
    assert cases[0].id == "t001"


def test_blank_lines_are_skipped(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.jsonl", f"\n{_line('a')}\n\n   \n{_line('b')}\n")
    assert [c.id for c in load_cases(path)] == ["a", "b"]


def test_duplicate_case_id_rejected_with_both_line_numbers(tmp_path: Path) -> None:
    text = "\n".join([_line("a"), _line("b"), "", _line("a")]) + "\n"
    path = _write(tmp_path / "c.jsonl", text)
    with pytest.raises(CaseFileError) as info:
        load_cases(path)
    message = str(info.value)
    assert "duplicate case id 'a'" in message
    assert "line 1" in message
    assert "line 4" in message
    assert "c.jsonl" in message


def test_duplicate_id_across_splits_is_still_rejected(tmp_path: Path) -> None:
    text = f"{_line('a')}\n{_line('a', split='holdout')}\n"
    with pytest.raises(CaseFileError, match="duplicate"):
        load_cases(_write(tmp_path / "c.jsonl", text))


def test_malformed_json_line_rejected_with_line_number(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.jsonl", f"{_line('a')}\n{{not json\n")
    with pytest.raises(CaseFileError, match=r"c\.jsonl:2: invalid JSON"):
        load_cases(path)


def test_non_object_line_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path / "c.jsonl", "[1, 2]\n")
    with pytest.raises(CaseFileError, match=r":1: .*JSON object"):
        load_cases(path)


def test_invalid_case_rejected_without_leaking_input(tmp_path: Path) -> None:
    secret = "ABCDE1234F"
    line = json.dumps({"id": "a", "input": {"pan": secret}, "tier": "bogus"})
    path = _write(tmp_path / "c.jsonl", line + "\n")
    with pytest.raises(CaseFileError) as info:
        load_cases(path)
    assert ":1: " in str(info.value)
    assert "tier" in str(info.value)
    assert secret not in str(info.value)


def test_missing_cases_file(tmp_path: Path) -> None:
    with pytest.raises(CaseFileError, match="not found"):
        load_cases(tmp_path / "nope.jsonl")


def test_holdout_case_never_loads_for_dev_split(tmp_path: Path) -> None:
    text = f"{_line('d1')}\n{_line('h1', split='holdout')}\n{_line('d2', split='dev')}\n"
    path = _write(tmp_path / "c.jsonl", text)
    assert [c.id for c in load_cases(path, "dev")] == ["d1", "d2"]
    assert [c.id for c in load_cases(path)] == ["d1", "d2"]
    assert [c.id for c in load_cases(path, "holdout")] == ["h1"]
    assert [c.id for c in load_cases(path, None)] == ["d1", "h1", "d2"]


# --- cases_hash -------------------------------------------------------------


def test_cases_hash_unchanged_by_key_order_and_line_endings(tmp_path: Path) -> None:
    a = '{"id": "a", "input": {"x": 1, "y": 2}, "tags": ["t"]}'
    a_reordered = '{"tags": ["t"], "input": {"y": 2, "x": 1}, "id": "a"}'
    b = '{"id": "b", "input": {"x": 3}}'
    lf = _write(tmp_path / "lf.jsonl", f"{a}\n{b}\n")
    crlf = _write(tmp_path / "crlf.jsonl", f"{b}\r\n{a_reordered}\r\n")
    assert cases_hash(load_cases(lf)) == cases_hash(load_cases(crlf))


def test_cases_hash_changes_with_content(tmp_path: Path) -> None:
    one = _write(tmp_path / "1.jsonl", '{"id": "a", "input": {"x": 1}}\n')
    two = _write(tmp_path / "2.jsonl", '{"id": "a", "input": {"x": 2}}\n')
    first, second = cases_hash(load_cases(one)), cases_hash(load_cases(two))
    assert first != second
    assert len(first) == 64


# --- fingerprint ------------------------------------------------------------


def _project(tmp_path: Path) -> Path:
    (tmp_path / "prompts").mkdir()
    _write(tmp_path / "prompts" / "system.txt", "be terse\n")
    _write(tmp_path / "app.py", "print('hi')\n")
    _write(tmp_path / "README.md", "docs\n")
    return tmp_path


def test_fingerprint_changes_only_when_matched_file_changes(tmp_path: Path) -> None:
    root = _project(tmp_path)
    globs = ["prompts/**/*.txt", "app.py"]
    before = fingerprint(globs, root, {})

    _write(root / "README.md", "edited docs\n")  # not matched
    assert fingerprint(globs, root, {}) == before

    _write(root / "app.py", "print('hi')\r\n")  # CRLF only
    assert fingerprint(globs, root, {}) == before

    _write(root / "prompts" / "system.txt", "be verbose\n")  # matched
    assert fingerprint(globs, root, {}) != before


def test_fingerprint_changes_with_env_value_not_order(tmp_path: Path) -> None:
    root = _project(tmp_path)
    base = fingerprint(["app.py"], root, {"MODEL": "m1", "TEMP": "0"})
    assert fingerprint(["app.py"], root, {"TEMP": "0", "MODEL": "m1"}) == base
    assert fingerprint(["app.py"], root, {"MODEL": "m2", "TEMP": "0"}) != base


def test_fingerprint_changes_when_matched_file_added(tmp_path: Path) -> None:
    root = _project(tmp_path)
    before = fingerprint(["prompts/*.txt"], root, {})
    _write(root / "prompts" / "user.txt", "hello\n")
    assert fingerprint(["prompts/*.txt"], root, {}) != before


def test_fingerprint_independent_of_glob_order_and_overlap(tmp_path: Path) -> None:
    root = _project(tmp_path)
    one = fingerprint(["app.py", "prompts/*.txt"], root, {})
    assert fingerprint(["prompts/*.txt", "app.py", "*.py"], root, {}) == one


@pytest.mark.parametrize("pattern", ["../secret.txt", "a/../../b", "/etc/passwd", "C:/x", ""])
def test_fingerprint_rejects_globs_escaping_root(tmp_path: Path, pattern: str) -> None:
    with pytest.raises(ValueError, match="glob"):
        fingerprint([pattern], _project(tmp_path), {})
