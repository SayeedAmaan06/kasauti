"""Small shared helpers. Owned by the lead."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

MISSING: Any = object()
_INDEX = re.compile(r"-?[0-9]+")


def canonical_json(value: Any) -> str:
    """JSON with sorted keys and no insignificant whitespace, for hashing and equality."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def get_path(value: Any, path: str) -> Any:
    """Read a dotted path such as ``items.0.name``. Returns ``MISSING`` when absent."""
    current = value
    for part in path.split("."):
        if isinstance(current, dict):
            if part not in current:
                return MISSING
            current = current[part]
        elif isinstance(current, list):
            if _INDEX.fullmatch(part) is None or not -len(current) <= int(part) < len(current):
                return MISSING
            current = current[int(part)]
        else:
            return MISSING
    return current
