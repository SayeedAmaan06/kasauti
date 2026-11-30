"""Output cache: one JSON file per (fingerprint, case, trial).

``Cache(root)`` stores files under ``root / ".kasauti" / "cache"``; pass the
directory holding ``kasauti.yaml`` as ``root``. Errored outputs are never cached.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path

from pydantic import ValidationError

from kasauti.models import Case, CaseOutput
from kasauti.util import canonical_json, sha256_hex

log = logging.getLogger("kasauti.cache")

CACHE_SUBDIR = Path(".kasauti") / "cache"
_KEY = re.compile(r"[0-9a-f]{64}")


def cache_key(fingerprint: str, case: Case, trial: int) -> str:
    """SHA-256 over what decides the target's reply: fingerprint, case id and input, trial."""
    return sha256_hex(
        canonical_json(
            {"fingerprint": fingerprint, "case_id": case.id, "input": case.input, "trial": trial}
        )
    )


class Cache:
    def __init__(self, root: Path) -> None:
        self.dir = root / CACHE_SUBDIR

    def _path(self, key: str) -> Path:
        if not _KEY.fullmatch(key):
            raise ValueError("cache key must be 64 lowercase hex characters")
        return self.dir / f"{key}.json"

    def get(self, key: str) -> CaseOutput | None:
        path = self._path(key)
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("ignoring unreadable cache entry %s: %s", key, type(exc).__name__)
            return None
        try:
            out = CaseOutput.model_validate_json(text)
        except ValidationError:
            log.warning("ignoring unreadable cache entry %s", key)
            return None
        return out.model_copy(update={"cached": True})

    def put(self, key: str, out: CaseOutput) -> None:
        path = self._path(key)
        if out.error is not None:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        body = out.model_copy(update={"cached": False}).model_dump_json()
        fd, tmp_name = tempfile.mkstemp(dir=self.dir, prefix=f".{key}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(body)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
