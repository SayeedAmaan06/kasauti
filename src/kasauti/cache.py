"""Output cache: one JSON file per (fingerprint, case, trial).

``Cache(root)`` stores files under ``root / ".kasauti" / "cache"``; pass the
directory holding ``kasauti.yaml`` as ``root``. ``Cache(root, directory=...)``
uses an explicit directory instead (``--cache-dir``), relative to ``root`` when
not absolute. A directory that lies under ``root`` must still resolve under it,
so a committed symlink cannot point the cache elsewhere. Errored outputs are
never cached, and a file larger than ``MAX_CACHE_FILE_BYTES`` is never read.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import BinaryIO

from pydantic import ValidationError

from kasauti.models import Case, CaseOutput
from kasauti.targets.which import resolve_executable
from kasauti.util import canonical_json, sha256_hex

log = logging.getLogger("kasauti.cache")

CACHE_SUBDIR = Path(".kasauti") / "cache"
# Largest cache file read back. Larger files are ignored as misses, unread.
MAX_CACHE_FILE_BYTES = 64 * 1024 * 1024
# How long ``git ls-files`` may take before the cache is treated as untracked.
GIT_TIMEOUT_S = 30.0
_KEY = re.compile(r"[0-9a-f]{64}")
_NOT_A_REPO = b"not a git repository"


class CacheDirError(ValueError):
    """The cache directory resolves outside the config root it lies under."""


class CacheTrackingError(RuntimeError):
    """git could not say which cache files it tracks."""


def cache_key(fingerprint: str, case: Case, trial: int) -> str:
    """SHA-256 over what decides the target's reply: fingerprint, case id and input, trial."""
    return sha256_hex(
        canonical_json(
            {"fingerprint": fingerprint, "case_id": case.id, "input": case.input, "trial": trial}
        )
    )


def _cache_dir(root: Path, directory: Path | None) -> Path:
    """The resolved cache directory; refuses one under ``root`` that resolves outside it."""
    base = root.absolute()
    chosen = base / (CACHE_SUBDIR if directory is None else directory)
    resolved = chosen.resolve()
    lexically_inside = Path(os.path.normpath(chosen)).is_relative_to(os.path.normpath(base))
    if lexically_inside and not resolved.is_relative_to(base.resolve()):
        raise CacheDirError("the cache directory resolves outside the config directory")
    return resolved


class Cache:
    def __init__(self, root: Path, *, directory: Path | None = None) -> None:
        self.dir = _cache_dir(root, directory)

    def _path(self, key: str) -> Path:
        if not _KEY.fullmatch(key):
            raise ValueError("cache key must be 64 lowercase hex characters")
        return self.dir / f"{key}.json"

    def _read(self, key: str, path: Path) -> bytes | None:
        """The file's bytes, or None when missing, unreadable or over the size cap."""
        try:
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                # A FIFO or device would block or never end.
                log.warning("ignoring cache entry %s: not a regular file", key)
                return None
            if info.st_size > MAX_CACHE_FILE_BYTES:
                log.warning(
                    "ignoring cache entry %s: larger than MAX_CACHE_FILE_BYTES (%d)",
                    key,
                    MAX_CACHE_FILE_BYTES,
                )
                return None
            with path.open("rb") as handle:
                data = _bounded_read(handle, info.st_size)
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.warning("ignoring unreadable cache entry %s: %s", key, type(exc).__name__)
            return None
        if len(data) > MAX_CACHE_FILE_BYTES:
            log.warning("ignoring cache entry %s: larger than MAX_CACHE_FILE_BYTES", key)
            return None
        return data

    def get(self, key: str) -> CaseOutput | None:
        path = self._path(key)
        data = self._read(key, path)
        if data is None:
            return None
        try:
            out = CaseOutput.model_validate_json(data.decode("utf-8"))
        except (UnicodeDecodeError, ValidationError):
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

    def tracked_files(self) -> list[str]:
        """Cache files git tracks, relative to the cache directory.

        Empty when git is not installed, the directory does not exist, or it is
        not inside a repository. Any other git failure (``safe.directory``, a
        timeout) raises ``CacheTrackingError``: the answer is unknown, and a CI
        guard must not read that as "nothing tracked".
        """
        git = resolve_executable("git", Path.cwd(), os.environ)
        if git is None or not self.dir.is_dir():
            return []
        done = _run_git(git, self.dir)
        if done.returncode != 0:
            if _NOT_A_REPO in done.stderr:
                return []
            raise CacheTrackingError(f"git ls-files failed with exit code {done.returncode}")
        names = done.stdout.decode("utf-8", errors="replace").split("\0")
        return sorted(name for name in names if name)


def _bounded_read(handle: BinaryIO, size: int) -> bytes:
    """At most ``MAX_CACHE_FILE_BYTES + 1`` bytes, asking first for the stat size plus one.

    Asking for only the file's size keeps a hit from allocating the whole cap. A file
    that grew after the stat returns that extra byte, and the rest is read up to the
    cap, so the result is always identical to ``handle.read(MAX_CACHE_FILE_BYTES + 1)``.
    """
    first = min(size, MAX_CACHE_FILE_BYTES) + 1
    data = handle.read(first)
    if len(data) < first or len(data) > MAX_CACHE_FILE_BYTES:
        return data
    return data + handle.read(MAX_CACHE_FILE_BYTES + 1 - len(data))


def _run_git(git: str, directory: Path) -> subprocess.CompletedProcess[bytes]:
    """``git ls-files`` in ``directory``, with repository-configured hooks disabled."""
    env = {**os.environ, "LC_ALL": "C", "LANGUAGE": "C", "GIT_OPTIONAL_LOCKS": "0"}
    argv = [git, "-c", "core.fsmonitor=", "ls-files", "-z", "--", "."]
    try:
        return subprocess.run(  # noqa: S603 - fixed argv; git resolved from PATH, never cwd
            argv, cwd=directory, env=env, capture_output=True, timeout=GIT_TIMEOUT_S, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CacheTrackingError(f"could not run git: {type(exc).__name__}") from None
