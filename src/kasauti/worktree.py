"""A hash of the uncommitted state of a checkout, for the output cache key.

Without ``fingerprint`` globs the cache key holds the checkout's commit, written
``<sha>+dirty`` when files changed. Every edit made while dirty would then share one
key, so a broken target could replay the outputs of the working one. This module
hashes what ``<sha>+dirty`` leaves out: ``git diff HEAD`` under the config directory,
and the names and contents of untracked files there, Kasauti's own ``.kasauti``
excluded. The work is bounded: past ``MAX_STATE_BYTES`` it gives up and returns None,
and the caller then runs without the cache.
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
from pathlib import Path

from kasauti.targets.which import resolve_executable

logger = logging.getLogger("kasauti.worktree")

# The most diff output plus untracked file content read for one state hash.
MAX_STATE_BYTES = 64 * 1024 * 1024
GIT_TIMEOUT_S = 60.0
OWN_FILES_PATHSPEC = ":(exclude).kasauti"
_CHUNK = 1024 * 1024


class _TooLarge(Exception):
    """The state would take more than ``MAX_STATE_BYTES`` to hash."""


def _git_stdout(git: str, root: Path, *args: str) -> bytes | None:
    """``git args`` in ``root``: at most ``MAX_STATE_BYTES`` of stdout, or None on failure."""
    try:
        with subprocess.Popen(  # noqa: S603 - fixed argv, git resolved from absolute PATH entries
            [git, *args],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as proc:
            assert proc.stdout is not None
            data = proc.stdout.read(MAX_STATE_BYTES + 1)
            if len(data) > MAX_STATE_BYTES:
                proc.kill()
                raise _TooLarge
            code = proc.wait(timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("git %s failed: %s", args[0], type(exc).__name__)
        return None
    return data if code == 0 else None


def _untracked_digest(root: Path, listing: bytes, budget: int) -> bytes:
    """Names and content hashes of the untracked files git listed (NUL separated)."""
    digest = hashlib.sha256()
    for raw in sorted(name for name in listing.split(b"\0") if name):
        path = root / os.fsdecode(raw)
        digest.update(raw + b"\0")
        if path.is_symlink():
            digest.update(os.fsencode(os.readlink(path)))
            continue
        if not path.is_file():
            # A nested repository, a FIFO or a socket: name it, never read it.
            digest.update(b"<not a regular file>")
            continue
        size = path.stat().st_size
        budget -= size
        if budget < 0:
            raise _TooLarge
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.digest()


def worktree_state(root: Path) -> str | None:
    """sha256 of the uncommitted changes under ``root``, or None when it cannot be told.

    None when git is missing or fails, when ``root`` is not in a repository with a
    commit, or when the state is larger than ``MAX_STATE_BYTES``.
    """
    git = resolve_executable("git", Path.cwd(), os.environ)
    if git is None:
        return None
    try:
        diff = _git_stdout(
            git, root, "diff", "HEAD", "--binary", "--no-ext-diff", "--", ".", OWN_FILES_PATHSPEC
        )
        listing = _git_stdout(
            git,
            root,
            "ls-files",
            "--others",
            "--exclude-standard",
            "-z",
            "--",
            ".",
            OWN_FILES_PATHSPEC,
        )
        if diff is None or listing is None:
            return None
        untracked = _untracked_digest(root, listing, MAX_STATE_BYTES - len(diff))
    except _TooLarge:
        logger.debug("working tree state is larger than %d bytes", MAX_STATE_BYTES)
        return None
    except OSError as exc:
        logger.debug("could not hash an untracked file: %s", type(exc).__name__)
        return None
    return hashlib.sha256(hashlib.sha256(diff).digest() + untracked).hexdigest()
