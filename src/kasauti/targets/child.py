"""The handle the ``command`` target holds on a started child, however it was started."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

# ``creationflags`` value that gives a Windows child its own process group.
CREATE_NEW_PROCESS_GROUP = 0x00000200


@dataclass(frozen=True)
class Child:
    """A started child: its stdout stream and the operations the target needs."""

    pid: int
    stdout: asyncio.StreamReader
    feed: Callable[[bytes], Awaitable[None]]
    wait: Callable[[], Awaitable[int]]
    poll: Callable[[], int | None]
    kill: Callable[[], None]
    close: Callable[[], None]
