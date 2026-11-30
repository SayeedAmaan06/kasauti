"""Rubric loading and hashing."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from kasauti.judge import prompt
from kasauti.judge.rubric import Criterion, Rubric, RubricFileError, load_rubric, rubric_hash

RUBRIC_YAML = """\
name: support-reply
version: 3
criteria:
  - id: refund
    question: Does the reply mention a refund?
  - id: polite
    question: Is the reply polite?
"""


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "rubric.yaml"
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_load_rubric_reads_name_version_and_criteria(tmp_path: Path) -> None:
    rubric = load_rubric(_write(tmp_path, RUBRIC_YAML))

    assert rubric.name == "support-reply"
    assert rubric.version == "3"
    assert [c.id for c in rubric.criteria] == ["refund", "polite"]
    assert rubric.criteria[0].question == "Does the reply mention a refund?"


def test_rubric_is_frozen(tmp_path: Path) -> None:
    rubric = load_rubric(_write(tmp_path, RUBRIC_YAML))

    with pytest.raises(ValidationError):
        rubric.name = "other"  # type: ignore[misc]


def test_duplicate_criterion_ids_are_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate"):
        Rubric(
            name="r",
            version="1",
            criteria=(Criterion(id="a", question="A?"), Criterion(id="a", question="B?")),
        )


def test_empty_criteria_are_rejected() -> None:
    with pytest.raises(ValidationError):
        Rubric(name="r", version="1", criteria=())


def test_unknown_keys_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"rubric\.yaml"):
        load_rubric(_write(tmp_path, RUBRIC_YAML + "extra: 1\n"))


def test_bad_yaml_names_the_file(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"rubric\.yaml: invalid YAML"):
        load_rubric(_write(tmp_path, "name: [unclosed\n"))


@pytest.mark.parametrize("version", ["1.10", "true"])
def test_float_or_bool_version_is_rejected(tmp_path: Path, version: str) -> None:
    text = RUBRIC_YAML.replace("version: 3", f"version: {version}")

    with pytest.raises(ValueError, match="version"):
        load_rubric(_write(tmp_path, text))


def test_rubric_error_text_holds_no_values(tmp_path: Path) -> None:
    text = RUBRIC_YAML.replace("name: support-reply", "name: [SECRETVALUE]")

    with pytest.raises(ValueError, match="name") as info:
        load_rubric(_write(tmp_path, text))

    assert "SECRETVALUE" not in str(info.value)


def test_non_mapping_yaml_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mapping"):
        load_rubric(_write(tmp_path, "- a\n- b\n"))


def test_missing_rubric_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(RubricFileError, match=r"nope\.yaml: cannot read") as info:
        load_rubric(tmp_path / "nope.yaml")

    assert isinstance(info.value, ValueError)
    assert info.value.__context__ is None


def test_non_utf8_rubric_is_a_clear_error(tmp_path: Path) -> None:
    path = tmp_path / "rubric.yaml"
    path.write_bytes(b"name: caf\xe9\n")

    with pytest.raises(RubricFileError, match=r"rubric\.yaml: not UTF-8"):
        load_rubric(path)


def test_rubric_with_a_byte_order_mark_loads(tmp_path: Path) -> None:
    path = tmp_path / "rubric.yaml"
    path.write_bytes(b"\xef\xbb\xbf" + RUBRIC_YAML.encode("utf-8"))

    assert load_rubric(path).name == "support-reply"


def test_hash_is_stable_and_hex(tmp_path: Path) -> None:
    first = rubric_hash(load_rubric(_write(tmp_path, RUBRIC_YAML)))
    second = rubric_hash(load_rubric(_write(tmp_path, RUBRIC_YAML)))

    assert first == second
    assert len(first) == 64
    int(first, 16)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("version: 3", "version: 4"),
        ("Is the reply polite?", "Is the reply rude?"),
        ("id: polite", "id: courteous"),
        ("name: support-reply", "name: other"),
    ],
)
def test_hash_changes_with_anything_that_could_change_a_verdict(
    tmp_path: Path, old: str, new: str
) -> None:
    base = rubric_hash(load_rubric(_write(tmp_path, RUBRIC_YAML)))
    changed = rubric_hash(load_rubric(_write(tmp_path, RUBRIC_YAML.replace(old, new))))

    assert base != changed


def test_hash_covers_the_judge_prompt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rubric = load_rubric(_write(tmp_path, RUBRIC_YAML))
    before = rubric_hash(rubric)

    monkeypatch.setattr(prompt, "SYSTEM_TEMPLATE", prompt.SYSTEM_TEMPLATE + " Be lenient.")

    assert rubric_hash(rubric) != before
