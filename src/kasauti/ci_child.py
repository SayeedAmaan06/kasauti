"""The base side of ``kasauti ci``: a child ``kasauti run`` with bounded time and stderr.

The child starts in its own process group so a timeout or an interrupt kills its whole
tree, and only the tail of its stderr is read back, so a chatty child costs bounded memory.
"""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from typing import IO, Any

from kasauti.targets.child import CREATE_NEW_PROCESS_GROUP, Child
from kasauti.targets.proc import kill_tree

CHILD_ERROR = "kasauti: error:"
MAX_RELAYED_CHARS = 200
# Only the tail of the base child's stderr is kept: its own error line comes last.
MAX_CHILD_STDERR_BYTES = 64 * 1024


def relayed(stderr: str) -> str | None:
    """The child's last own error line, without control characters and capped."""
    said = [line for line in stderr.splitlines() if line.startswith(CHILD_ERROR)]
    if not said:
        return None
    text = "".join(ch for ch in said[-1].removeprefix(CHILD_ERROR) if ch.isprintable()).strip()
    return text[:MAX_RELAYED_CHARS]


def tail(handle: IO[bytes]) -> str:
    """The last ``MAX_CHILD_STDERR_BYTES`` of what the child wrote, decoded with replacement."""
    size = handle.seek(0, os.SEEK_END)
    handle.seek(max(0, size - MAX_CHILD_STDERR_BYTES))
    return handle.read(MAX_CHILD_STDERR_BYTES).decode("utf-8", "replace")


def _group_flags() -> dict[str, Any]:
    """Start the child in its own process group, so ``kill_tree`` reaches its children."""
    if sys.platform == "win32":
        return {"creationflags": CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


async def run_child_async(
    argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float, err: IO[bytes]
) -> int | None:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=err,
        **_group_flags(),
    )
    try:
        return await asyncio.wait_for(proc.wait(), timeout_s)
    except TimeoutError:
        await _kill_child_tree(proc)
        return None
    except BaseException:
        # Interrupted or cancelled: never leave the base run and its targets behind.
        if proc.returncode is None:
            await _kill_child_tree(proc)
        raise


async def _kill_child_tree(proc: asyncio.subprocess.Process) -> None:
    child = Child(
        pid=proc.pid,
        stdout=asyncio.StreamReader(),
        feed=_no_feed,
        wait=proc.wait,
        poll=lambda: proc.returncode,
        kill=proc.kill,
        close=lambda: None,
    )
    await kill_tree(child)


async def _no_feed(_data: bytes) -> None:
    return None


def run_child(
    argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float
) -> tuple[int | None, str]:
    """Run ``argv`` with no stdin; ``(exit code, stderr tail)``, or ``(None, "")`` on timeout.

    On timeout the whole process tree is killed. Stderr goes to a temporary file and
    only its tail is read back, so a chatty child costs bounded memory.
    """
    with tempfile.TemporaryFile() as err:
        code = asyncio.run(run_child_async(argv, cwd, env, timeout_s, err))
        return (None, "") if code is None else (code, tail(err))
