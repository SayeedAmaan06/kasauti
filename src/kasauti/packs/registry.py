"""Find task packs through the ``kasauti.packs`` entry-point group.

A pack is any object implementing :class:`kasauti.protocols.Pack`, published as
an entry point whose name equals the pack's ``name``::

    [project.entry-points."kasauti.packs"]
    mypack = "my_package.pack:PACK"

A pack that fails to import, is not a ``Pack`` or is published twice is reported
by name and skipped; the other packs still load.

Discovery runs once per process and is cached: a package installed after the first
lookup is not seen until :func:`clear_pack_cache` is called (tests do this).
"""

from __future__ import annotations

import logging
from difflib import get_close_matches
from functools import lru_cache
from importlib.metadata import EntryPoint, entry_points

from kasauti.protocols import Pack

logger = logging.getLogger("kasauti.packs")

ENTRY_POINT_GROUP = "kasauti.packs"
BUILTIN_PACKAGE = "kasauti"


class PackNotFound(LookupError):
    """No pack of that name loaded. The message names the nearest one or the failure."""


def _load_one(entry: EntryPoint) -> Pack | str:
    """The pack behind ``entry``, or a one-line reason it cannot be used."""
    try:
        obj = entry.load()
    except Exception as exc:
        # Only the type: an import error's text can quote paths or config values.
        return f"failed to load: {type(exc).__name__}"
    if not isinstance(obj, Pack):
        return f"{entry.value} does not implement Pack"
    if obj.name != entry.name:
        return f"entry point {entry.name!r} names a pack called {obj.name!r}; they must match"
    return obj


def _builtin_first(entry: EntryPoint) -> bool:
    """Sort key: False (first) for entry points published by kasauti itself."""
    return entry.value.split(":", 1)[0].split(".")[0] != BUILTIN_PACKAGE


def discover_packs() -> tuple[dict[str, Pack], dict[str, str]]:
    """``(packs, failures)``: loaded packs by name, and a reason per pack that failed.

    Cached for the process (see :func:`clear_pack_cache`); each call returns fresh
    dicts, so a caller that changes them does not change the cache.

    When two installed distributions publish the same name, kasauti's own entry point
    claims it (otherwise the first found) and later ones are ignored, even when the
    first fails to load, so a stray package can never stand in for a built-in pack.
    A duplicate whose first pack loaded is noted in ``failures`` too.
    """
    packs, failures = _discover_once()
    return dict(packs), dict(failures)


def clear_pack_cache() -> None:
    """Forget the cached discovery, so the next lookup reads the entry points again."""
    _discover_once.cache_clear()


@lru_cache(maxsize=1)
def _discover_once() -> tuple[dict[str, Pack], dict[str, str]]:
    packs: dict[str, Pack] = {}
    failures: dict[str, str] = {}
    claimed: set[str] = set()
    for entry in sorted(entry_points(group=ENTRY_POINT_GROUP), key=_builtin_first):
        if entry.name in claimed:
            if entry.name in packs:
                failures[entry.name] = (
                    f"published more than once; kept the first, ignored {entry.value}"
                )
            logger.warning("pack %r is published more than once; keeping the first", entry.name)
            continue
        claimed.add(entry.name)
        loaded = _load_one(entry)
        if isinstance(loaded, str):
            failures[entry.name] = loaded
            logger.warning("pack %r skipped: %s", entry.name, loaded)
        else:
            packs[entry.name] = loaded
    return packs, failures


def load_packs() -> dict[str, Pack]:
    """Every pack that loads, by name. Failures are logged and skipped."""
    packs, _ = discover_packs()
    return packs


def get_pack(name: str) -> Pack:
    """The pack called ``name``. Raises :class:`PackNotFound` with the nearest name."""
    packs, failures = discover_packs()
    if name in packs:
        return packs[name]
    if name in failures:
        raise PackNotFound(f"pack {name!r} {failures[name]}")
    nearest = get_close_matches(name, list(packs), n=1)
    if nearest:
        raise PackNotFound(f"unknown pack {name!r}; did you mean {nearest[0]!r}?")
    known = ", ".join(sorted(packs)) or "none"
    raise PackNotFound(f"unknown pack {name!r}; known packs: {known}")
