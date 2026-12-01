"""Versioned yes/no rubrics for the LLM judge.

A rubric file is YAML::

    name: support-reply
    version: 3
    criteria:
      - id: refund
        question: Does the reply mention a refund?

``rubric_hash`` covers the rubric and the judge prompt, response schema and format
version, so any change that could move a verdict changes the hash and voids an old
calibration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator

from kasauti.config import duplicate_keys
from kasauti.judge import prompt
from kasauti.judge.files import duplicate_key_text, read_text
from kasauti.models import Model
from kasauti.util import canonical_json, sha256_hex


class Criterion(Model):
    id: str = Field(min_length=1, pattern=r"^\S+$")
    question: str = Field(min_length=1)


class Rubric(Model):
    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    criteria: tuple[Criterion, ...] = Field(min_length=1)

    @field_validator("version", mode="before")
    @classmethod
    def _version_as_text(cls, value: Any) -> Any:
        # YAML reads 1.10 as the float 1.1 and yes/true as bools: refuse both.
        if isinstance(value, bool | float):
            raise ValueError("version must be an integer or a quoted string")
        return str(value) if isinstance(value, int) else value

    @model_validator(mode="after")
    def _unique_ids(self) -> Rubric:
        ids = [c.id for c in self.criteria]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate criterion id(s): {', '.join(duplicates)}")
        return self


class RubricFileError(ValueError):
    """A rubric file could not be read: missing, unreadable or not UTF-8."""


def load_rubric(path: Path | str) -> Rubric:
    """Read and validate a rubric file. Errors name the file."""
    path = Path(path)
    text = read_text(path, RubricFileError)
    repeated: list[tuple[str, int, int]] = []
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        repeated = duplicate_keys(node) if node is not None else []
        data = _BAD_YAML if repeated else yaml.safe_load(text)
    except yaml.YAMLError:
        data = _BAD_YAML
    if repeated:
        raise ValueError(_repeated_message(path, repeated))
    if data is _BAD_YAML:
        raise ValueError(f"{path.name}: invalid YAML")
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: a rubric must be a YAML mapping")
    try:
        return Rubric.model_validate(data)
    except ValidationError as exc:
        raise ValueError(f"{path.name}: invalid rubric: {_summarise(exc)}") from None


_BAD_YAML = object()
_KNOWN_KEYS = frozenset(Rubric.model_fields) | frozenset(Criterion.model_fields)


def _repeated_message(path: Path, repeated: list[tuple[str, int, int]]) -> str:
    """One line per repeated key, naming both lines; YAML would keep the last silently."""
    return "\n".join(
        f"{path.name}:{again}: {duplicate_key_text(key, _KNOWN_KEYS)} (first at line {first})"
        for key, first, again in repeated
    )


def _summarise(exc: ValidationError) -> str:
    """Field locations and messages only, never the offending values."""
    return "; ".join(
        f"{'.'.join(str(part) for part in err['loc']) or 'rubric'}: {err['msg']}"
        for err in exc.errors()
    )


def rubric_hash(rubric: Rubric) -> str:
    """SHA-256 over the rubric and everything in the judge call that could change a verdict."""
    material = {
        "rubric": rubric.model_dump(mode="json"),
        "format_version": prompt.FORMAT_VERSION,
        "system": prompt.SYSTEM_TEMPLATE,
        "user": prompt.USER_TEMPLATE,
        "schema": prompt.response_schema(rubric),
    }
    return sha256_hex(canonical_json(material))
