"""Human yes/no labels for judge calibration, read from CSV or JSON Lines.

A CSV file has columns ``id``, ``output``, ``human`` and an optional ``input``; every
cell is text. A ``.jsonl`` file holds one object per line with the same keys, where
``output`` and ``input`` may be any JSON value. ``JudgeCheck`` judges a non-string
value as canonical JSON, so a label whose ``output`` is the target's real JSON output
(and whose ``input`` is the case input) is judged exactly as ``JudgeCheck.score``
would judge it. Errors name the file and line, never a cell value.
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import Field, JsonValue, ValidationError

from kasauti.judge.files import (
    DuplicateKeyError,
    duplicate_key_text,
    invalid_fields,
    read_text,
    unique_pairs,
)
from kasauti.models import Model

_YES = frozenset({"yes", "y", "true", "t", "1"})
_NO = frozenset({"no", "n", "false", "f", "0"})
_REQUIRED_COLUMNS = ("id", "output", "human")
_KNOWN_COLUMNS = (*_REQUIRED_COLUMNS, "input")
_JSONL_SUFFIXES = frozenset({".jsonl", ".ndjson"})


class LabelFileError(ValueError):
    """A label file could not be read: missing, unreadable or not UTF-8."""


class Label(Model):
    """One judged item with a human yes/no verdict.

    ``output`` and ``input`` are JSON values: a string is judged as is, anything else
    as canonical JSON, the same rule ``JudgeCheck.score`` applies.
    """

    id: str = Field(min_length=1)
    output: JsonValue
    human: bool
    input: JsonValue = ""


def _parse_human(value: str, line: int) -> bool:
    text = value.strip().lower()
    if text in _YES:
        return True
    if text in _NO:
        return False
    raise ValueError(f"line {line}: 'human' must be yes or no")


def _row_label(row: dict[str | Any, str | Any], line: int) -> Label:
    """One CSV row as a ``Label``. Errors name the line, never the cell values."""
    values = [row.get(column) for column in _REQUIRED_COLUMNS]
    if any(not isinstance(value, str) for value in values) or None in row:
        raise ValueError(f"line {line}: expected the columns id, output, human")
    label_id, output, human = (str(value) for value in values)
    if not label_id.strip():
        raise ValueError(f"line {line}: empty id")
    return Label(
        id=label_id,
        output=output,
        human=_parse_human(human, line),
        input=row.get("input") or "",
    )


def _csv_labels(text: str) -> list[Label]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    problem = ""
    fieldnames: list[str] = []
    try:
        fieldnames = list(reader.fieldnames or [])
    except csv.Error:
        problem = f"line {max(reader.line_num, 1)}: malformed CSV"
    if problem:
        raise ValueError(problem)
    repeated = next((c for i, c in enumerate(fieldnames) if c in fieldnames[:i]), None)
    if repeated is not None:
        # DictReader would keep the last cell of a repeated column silently.
        why = duplicate_key_text(repeated, _KNOWN_COLUMNS, what="column")
        raise ValueError(f"line {max(reader.line_num, 1)}: {why}")
    missing = [c for c in _REQUIRED_COLUMNS if c not in fieldnames]
    if missing:
        raise ValueError(f"missing column(s): {', '.join(missing)}")
    labels: list[Label] = []
    try:
        labels = [_row_label(row, reader.line_num) for row in reader]
    except csv.Error:
        problem = f"line {reader.line_num}: malformed CSV"
    if problem:
        raise ValueError(problem)
    return labels


def _json_label(raw: str, line: int) -> Label:
    """One JSON Lines row as a ``Label``; ``human`` must be a JSON boolean."""
    data: Any = None
    problem = ""
    try:
        data = json.loads(raw, object_pairs_hook=unique_pairs)
    except DuplicateKeyError as exc:
        problem = f"line {line}: {duplicate_key_text(exc.key, Label.model_fields)}"
    except (ValueError, RecursionError):
        problem = f"line {line}: not JSON"
    if problem:
        raise ValueError(problem)
    if not isinstance(data, dict):
        raise ValueError(f"line {line}: expected an object")
    try:
        return Label.model_validate(data, strict=True)
    except ValidationError as exc:  # its text would echo values: keep field names only
        problem = f"line {line}: invalid label ({invalid_fields(exc, Label.model_fields)})"
    raise ValueError(problem)


def _jsonl_labels(text: str) -> list[Label]:
    # Split on "\n" only: JSON strings may hold U+2028 and other characters that
    # str.splitlines treats as line breaks.
    return [
        _json_label(raw.removesuffix("\r"), number)
        for number, raw in enumerate(text.split("\n"), start=1)
        if raw.strip()
    ]


def load_labels(path: Path | str) -> list[Label]:
    """Read labels from a CSV file, or JSON Lines when the suffix is ``.jsonl``."""
    path = Path(path)
    text = read_text(path, LabelFileError, newline="")
    reader = _jsonl_labels if path.suffix.lower() in _JSONL_SUFFIXES else _csv_labels
    problem = ""
    labels: list[Label] = []
    try:
        labels = reader(text)
    except ValidationError as exc:  # a model error would echo values: field names only
        problem = f"invalid label ({invalid_fields(exc, Label.model_fields)})"
    except ValueError as exc:  # raised by the readers above, value-free by construction
        problem = str(exc)
    if problem:
        raise ValueError(f"{path.name}: {problem}")
    counts = Counter(lab.id for lab in labels)
    duplicates = sorted(i for i, count in counts.items() if count > 1)
    if duplicates:
        raise ValueError(f"{path.name}: duplicate label id(s): {', '.join(duplicates)}")
    return labels
