"""Build a ``Target`` from its spec, and close it when done.

Every target's ``aclose`` releases what it created: the ``http`` and ``openai``
targets close their own httpx client, the ``python`` target shuts its thread
pool, and the ``command`` target kills any child still running. ``open_target``
guarantees that ``aclose`` runs.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from kasauti.models import TargetSpec
from kasauti.protocols import Target
from kasauti.targets.command import CommandTarget
from kasauti.targets.http import HttpTarget
from kasauti.targets.openai import OpenAITarget
from kasauti.targets.python import PythonTarget


def make_target(spec: TargetSpec, cwd: Path) -> Target:
    """``cwd`` is the directory holding ``kasauti.yaml``: the command's working
    directory and the import root of a ``python`` target. The caller must
    ``aclose`` it; prefer ``open_target``."""
    if spec.type == "command":
        return CommandTarget(spec, cwd)
    if spec.type == "http":
        return HttpTarget(spec)
    if spec.type == "python":
        return PythonTarget(spec, cwd)
    return OpenAITarget(spec)


@asynccontextmanager
async def open_target(spec: TargetSpec, cwd: Path) -> AsyncIterator[Target]:
    """``make_target`` as an async context manager that always calls ``aclose``."""
    target = make_target(spec, cwd)
    try:
        yield target
    finally:
        await target.aclose()
