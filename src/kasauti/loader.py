"""Load cases files and hash what decides a run: the cases and the target's files."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from pydantic import ValidationError

from kasauti.models import Case, Split
from kasauti.util import canonical_json, sha256_hex

logger = logging.getLogger("kasauti.loader")


class CaseFileError(ValueError):
    """A cases file is missing or malformed. The message names the file and line."""


class UnsafeGlobError(ValueError):
    """A fingerprint glob is empty, absolute or climbs out of the project root."""


def _validation_summary(err: ValidationError) -> str:
    """Field locations and messages only: never the offending input values."""
    parts = []
    for item in err.errors():
        loc = ".".join(str(p) for p in item["loc"]) or "case"
        parts.append(f"{loc}: {item['msg']}")
    return "; ".join(parts)


def _parse_line(path: Path, lineno: int, line: str) -> Case:
    try:
        data: Any = json.loads(line)
    except json.JSONDecodeError as err:
        raise CaseFileError(f"{path}:{lineno}: invalid JSON: {err.msg}") from None
    if not isinstance(data, dict):
        raise CaseFileError(f"{path}:{lineno}: each line must be a JSON object")
    try:
        return Case.model_validate(data)
    except ValidationError as err:
        raise CaseFileError(f"{path}:{lineno}: invalid case: {_validation_summary(err)}") from None


def load_cases(path: Path, split: Split | None = "dev") -> list[Case]:
    """Read a JSONL cases file, keeping only cases of ``split`` (``None`` keeps all).

    Blank lines are skipped. Duplicate ids are rejected across every split, so a
    holdout case can never shadow a dev case.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise CaseFileError(f"{path}: cases file not found") from None
    seen: dict[str, int] = {}
    cases: list[Case] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        case = _parse_line(path, lineno, line)
        if case.id in seen:
            raise CaseFileError(
                f"{path}: duplicate case id {case.id!r} on line {seen[case.id]} and line {lineno}"
            )
        seen[case.id] = lineno
        cases.append(case)
    kept = [c for c in cases if split is None or c.split == split]
    logger.debug("loaded %d of %d cases from %s", len(kept), len(cases), path)
    return kept


def cases_hash(cases: list[Case]) -> str:
    """sha256 of the cases sorted by id. Key order, case order and line endings never matter."""
    ordered = sorted(cases, key=lambda c: c.id)
    return sha256_hex(canonical_json([c.model_dump(mode="json") for c in ordered]))


def _check_glob(pattern: str) -> None:
    if not pattern.strip():
        raise UnsafeGlobError("fingerprint glob must not be empty")
    if PurePosixPath(pattern).is_absolute() or PureWindowsPath(pattern).anchor:
        raise UnsafeGlobError(f"fingerprint glob {pattern!r} must be relative to the root")
    if ".." in PureWindowsPath(pattern).parts:
        raise UnsafeGlobError(f"fingerprint glob {pattern!r} must not contain '..'")


def expand_globs(globs: list[str], root: Path) -> dict[str, list[Path]]:
    """Files each glob matches under ``root``. Raises ``UnsafeGlobError`` on an unsafe glob.

    A match that resolves outside ``root`` (through a symlink) is dropped.
    """
    resolved_root = root.resolve()
    matches: dict[str, list[Path]] = {}
    for pattern in globs:
        _check_glob(pattern)
        found = [
            p
            for p in root.glob(pattern)
            if p.is_file() and p.resolve().is_relative_to(resolved_root)
        ]
        matches[pattern] = sorted(found)
    return matches


def fingerprint(globs: list[str], root: Path, env: dict[str, str]) -> str:
    """sha256 over the matched files (CRLF read as LF) and the ``env`` items.

    It changes only when a matched file's path or content changes, a file starts
    or stops matching, or an ``env`` value changes.
    """
    files: set[Path] = set()
    for found in expand_globs(globs, root).values():
        files.update(found)
    entries = []
    for file in files:
        data = file.read_bytes().replace(b"\r\n", b"\n")
        entries.append([file.relative_to(root).as_posix(), hashlib.sha256(data).hexdigest()])
    payload = {"files": sorted(entries), "env": sorted(env.items())}
    return sha256_hex(canonical_json(payload))
