"""A JSONL cache of model-backed variants, so they replay with no client and no key.

One line per variant: ``{"source": <hash of the source input>, "op": <operator>,
"model": <model>, "input": <variant input>}``. The key is the source case's input,
not its id, so renaming a case keeps its variants.
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

from kasauti.models import Case
from kasauti.util import canonical_json, sha256_hex

log = logging.getLogger("kasauti.perturb.variant_cache")

Key = tuple[str, str, str]
_FIELDS = ("source", "op", "model", "input")


class VariantCacheMiss(LookupError):
    """A model-backed variant is not cached and there is no client to make it."""


def source_hash(case: Case) -> str:
    return sha256_hex(canonical_json(case.input))


class VariantCache:
    """Variants keyed by source hash, operator and model. ``path=None`` keeps them in memory."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._entries: dict[Key, dict[str, Any]] = {}
        if path is not None and path.exists():
            self._load(path)

    def _load(self, path: Path) -> None:
        with path.open(encoding="utf-8") as handle:
            for number, line in enumerate(handle, start=1):
                if line.strip():
                    self._entries.update([_parse_line(line, number, path)])
        log.debug("loaded %d cached variants from %s", len(self._entries), path)

    def get(self, case: Case, op: str, model: str) -> dict[str, Any] | None:
        """A copy of the cached variant, so callers cannot change the cache."""
        found = self._entries.get((source_hash(case), op, model))
        return copy.deepcopy(found) if found is not None else None

    def put(self, case: Case, op: str, model: str, variant: dict[str, Any]) -> None:
        """Append to the file first, then remember it, so memory never runs ahead of disk."""
        key = (source_hash(case), op, model)
        if self.path is not None:
            row = dict(zip(_FIELDS, (*key, variant), strict=True))
            line = json.dumps(row, ensure_ascii=False)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line + "\n")
        self._entries[key] = copy.deepcopy(variant)


def _parse_line(line: str, number: int, path: Path) -> tuple[Key, dict[str, Any]]:
    try:
        row = json.loads(line)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{path}: line {number} is not valid JSON") from exc
    if not isinstance(row, dict) or not all(f in row for f in _FIELDS):
        raise ValueError(f"{path}: line {number} needs keys {', '.join(_FIELDS)}")
    if not isinstance(row["input"], dict):
        raise ValueError(f"{path}: line {number} has an 'input' that is not an object")
    return (str(row["source"]), str(row["op"]), str(row["model"])), row["input"]
