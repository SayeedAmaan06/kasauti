"""Find the file a command name runs, without the process machinery of ``proc``.

The lookup uses the child's own ``PATH`` and ``PATHEXT`` and never the current
directory. A name holding a path separator resolves against ``cwd`` on every OS.
``kasauti.targets.proc`` re-exports ``resolve_executable``; modules that only need the
lookup (the cache, the manifest) import it from here and so never load asyncio.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
# Extensions tried on Windows when the child env has no PATHEXT.
DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"


def _env_value(env: Mapping[str, str], name: str, windows: bool) -> str | None:
    if not windows:
        return env.get(name)
    # Windows variable names are case-insensitive.
    return next((v for k, v in env.items() if k.upper() == name), None)


def _windows_file(base: Path, exts: list[str]) -> str | None:
    if base.suffix.lower() in exts and base.is_file():
        return str(base)
    for ext in exts:
        candidate = base.with_name(base.name + ext)
        if candidate.is_file():
            return str(candidate)
    return None


def _windows_lookup(name: str, cwd: Path, env: Mapping[str, str]) -> str | None:
    raw_ext = _env_value(env, "PATHEXT", True) or DEFAULT_PATHEXT
    exts = [e.strip().lower() for e in raw_ext.split(";") if e.strip()]
    normal = name.replace("\\", "/")
    if "/" in normal:
        base = Path(normal)
        return _windows_file(base if base.is_absolute() else cwd / base, exts)
    for directory in _absolute_entries(_env_value(env, "PATH", True), ";"):
        found = _windows_file(Path(directory) / name, exts)
        if found is not None:
            return found
    return None


def _absolute_entries(path: str | None, separator: str) -> list[str]:
    """PATH entries that are absolute; empty and relative ones would mean a cwd."""
    entries = (e.strip().strip('"') for e in (path or "").split(separator))
    return [e for e in entries if e and (os.path.isabs(e) or _drive(e))]


def _drive(entry: str) -> bool:
    """``C:\\dir`` is absolute on Windows even when checked from another OS."""
    return len(entry) > 2 and entry[1] == ":" and entry[2] in "\\/"


def _posix_lookup(name: str, cwd: Path, env: Mapping[str, str]) -> str | None:
    if "/" in name:
        base = Path(name)
        path = base if base.is_absolute() else cwd / base
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    search = os.pathsep.join(_absolute_entries(env.get("PATH", os.defpath), ":"))
    return shutil.which(name, path=search) if search else None


def resolve_executable(
    name: str, cwd: Path, env: Mapping[str, str], *, windows: bool = IS_WINDOWS
) -> str | None:
    """The file ``name`` runs, using the child env's PATH (and PATHEXT on Windows)."""
    if not name:
        return None
    return _windows_lookup(name, cwd, env) if windows else _posix_lookup(name, cwd, env)
