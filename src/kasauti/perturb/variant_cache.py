"""A JSONL cache of model-backed variants, so they replay with no client and no key.

One line per variant: ``{"source": <hash of the source input>, "op": <operator>,
"model": <model>, "prompt": <hash of the operator's prompts and format version>,
"input": <variant input>}``. The key is the source case's input, not its id, so
renaming a case keeps its variants; the prompt hash makes an edited prompt miss.

Each append is one ``os.write`` on a file opened for appending, which POSIX keeps
whole on local file systems. The cache assumes one writer process at a time (on
Windows, concurrent appends from several processes are not guaranteed whole). If a
run is still interrupted mid-line, the torn final
line (one with no newline that is not valid JSON) is skipped with a warning on load
and cut off before the next append. A corrupt line anywhere else is an error naming
its line number. Later lines win over earlier lines with the same key.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any

from kasauti.models import Case
from kasauti.util import canonical_json, sha256_hex

log = logging.getLogger("kasauti.perturb.variant_cache")

Key = tuple[str, str, str, str]
_FIELDS = ("source", "op", "model", "prompt", "input")
_NEWLINE = b"\n"


class VariantCacheMiss(LookupError):
    """A model-backed variant is not cached and there is no client to make it."""


def source_hash(case: Case) -> str:
    return sha256_hex(canonical_json(case.input))


class VariantCache:
    """Variants keyed by source hash, operator, model and prompt hash.

    ``path=None`` keeps them in memory.
    """

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._entries: dict[Key, dict[str, Any]] = {}
        if path is not None and path.exists():
            self._load(path)

    def _load(self, path: Path) -> None:
        raw = path.read_bytes()
        cut = raw.rfind(_NEWLINE) + 1
        # Split on "\n" only: json.dumps leaves U+2028 unescaped, which splitlines() splits.
        try:
            lines = raw[:cut].decode("utf-8").split("\n")[:-1]
        except UnicodeDecodeError as exc:
            raise ValueError(f"{path}: is not valid UTF-8") from exc
        for number, line in enumerate(lines, start=1):
            if line.strip():
                self._entries.update([_parse_line(line, number, path)])
        tail = raw[cut:].decode("utf-8", errors="replace")
        if tail.strip():
            if _is_json(tail):
                self._entries.update([_parse_line(tail, len(lines) + 1, path)])
            else:
                log.warning("%s: skipping a truncated final line %d", path, len(lines) + 1)
        log.debug("loaded %d cached variants from %s", len(self._entries), path)

    def get(self, case: Case, op: str, model: str, prompt: str) -> dict[str, Any] | None:
        """A copy of the cached variant, so callers cannot change the cache."""
        found = self._entries.get((source_hash(case), op, model, prompt))
        return copy.deepcopy(found) if found is not None else None

    def put(self, case: Case, op: str, model: str, prompt: str, variant: dict[str, Any]) -> None:
        """Append to the file first, then remember it, so memory never runs ahead of disk."""
        key = (source_hash(case), op, model, prompt)
        if self.path is not None:
            row = dict(zip(_FIELDS, (*key, variant), strict=True))
            _append_line(self.path, json.dumps(row, ensure_ascii=False))
        self._entries[key] = copy.deepcopy(variant)


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return False
    return True


def _append_line(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    prefix = _mend_tail(path)
    data = prefix + line.encode("utf-8") + _NEWLINE
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0))
    try:
        written = os.write(fd, data)
        while written < len(data):
            written += os.write(fd, data[written:])
    finally:
        os.close(fd)


def _mend_tail(path: Path) -> bytes:
    """Make the file end at a line boundary before an append.

    A torn final line is cut off; a complete final line missing its newline gets one,
    returned as a prefix for the append.
    """
    if not path.exists() or path.stat().st_size == 0:
        return b""
    with path.open("rb") as handle:
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) == _NEWLINE:
            return b""
    raw = path.read_bytes()
    start = raw.rfind(_NEWLINE) + 1
    if _is_json(raw[start:].decode("utf-8", errors="replace")):
        return _NEWLINE
    log.warning("%s: cutting off a truncated final line before appending", path)
    with path.open("r+b") as handle:
        handle.truncate(start)
    return b""


def _parse_line(line: str, number: int, path: Path) -> tuple[Key, dict[str, Any]]:
    try:
        row = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: line {number} is not valid JSON") from exc
    if not isinstance(row, dict) or not all(f in row for f in _FIELDS):
        raise ValueError(f"{path}: line {number} needs keys {', '.join(_FIELDS)}")
    if not isinstance(row["input"], dict):
        raise ValueError(f"{path}: line {number} has an 'input' that is not an object")
    key = (str(row["source"]), str(row["op"]), str(row["model"]), str(row["prompt"]))
    return key, row["input"]
