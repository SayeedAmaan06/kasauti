"""Child processes for the ``command`` target: lookup, start, capped read, tree kill.

The executable is resolved here, not by the OS, so the lookup uses the child's
own ``PATH`` and ``PATHEXT`` and never the current directory. A name holding a
path separator resolves against the target ``cwd`` on every OS. On Windows a
``.cmd`` or ``.bat`` file runs through ``cmd.exe /d /s /c`` (see ``winshim``).
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path
from typing import Any

from kasauti.targets.child import CREATE_NEW_PROCESS_GROUP, Child
from kasauti.targets.which import IS_WINDOWS, resolve_executable
from kasauti.targets.winshim import UnsafeShimArgumentError, spawn_shim

log = logging.getLogger("kasauti.targets.proc")

__all__ = [
    "IS_WINDOWS",
    "Child",
    "UnsafeShimArgumentError",
    "kill_tree",
    "resolve_executable",
    "spawn",
]

SHIM_SUFFIXES = frozenset({".cmd", ".bat"})
# How long to wait for a killed tree to be reaped before giving up on it.
REAP_TIMEOUT_S = 5.0
_READ_CHUNK = 64 * 1024


class ExecutableNotFoundError(Exception):
    """``argv[0]`` names no executable file on the child's PATH or under ``cwd``."""


class OutputTooLargeError(Exception):
    """The child wrote more than the caller's byte limit to stdout."""


async def _feed_stream(writer: asyncio.StreamWriter, data: bytes) -> None:
    try:
        writer.write(data)
        await writer.drain()
    except (BrokenPipeError, ConnectionResetError):
        log.debug("child closed stdin before reading all input")
    finally:
        writer.close()


def _wrap_process(proc: asyncio.subprocess.Process) -> Child:
    stdin, stdout = proc.stdin, proc.stdout
    if stdin is None or stdout is None:
        raise OSError("child pipes were not created")

    async def feed(data: bytes) -> None:
        await _feed_stream(stdin, data)

    return Child(
        pid=proc.pid,
        stdout=stdout,
        feed=feed,
        wait=proc.wait,
        poll=lambda: proc.returncode,
        kill=proc.kill,
        close=lambda: None,
    )


async def spawn(argv: list[str], cwd: Path, env: dict[str, str]) -> Child:
    """Start ``argv`` without a shell. Raises ``ExecutableNotFoundError`` or ``OSError``."""
    exe = resolve_executable(argv[0], cwd, env)
    if exe is None:
        raise ExecutableNotFoundError
    if IS_WINDOWS and Path(exe).suffix.lower() in SHIM_SUFFIXES:
        return await spawn_shim(exe, argv[1:], cwd, env)
    extra: dict[str, Any] = {}
    if IS_WINDOWS:
        extra["creationflags"] = CREATE_NEW_PROCESS_GROUP
    else:
        extra["start_new_session"] = True
    proc = await asyncio.create_subprocess_exec(
        exe,
        *argv[1:],
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        **extra,
    )
    return _wrap_process(proc)


async def read_capped(reader: asyncio.StreamReader, limit: int) -> bytes:
    """Everything up to EOF; raises ``OutputTooLargeError`` once past ``limit`` bytes."""
    chunks: list[bytes] = []
    total = 0
    while chunk := await reader.read(_READ_CHUNK):
        total += len(chunk)
        if total > limit:
            raise OutputTooLargeError
        chunks.append(chunk)
    return b"".join(chunks)


async def exchange(child: Child, payload: bytes, limit: int) -> bytes:
    """Write ``payload`` to stdin while reading stdout, then wait for the exit."""
    feeder: asyncio.Future[None] = asyncio.ensure_future(child.feed(payload))
    try:
        stdout = await read_capped(child.stdout, limit)
        await feeder
    finally:
        if feeder.done() and not feeder.cancelled():
            feeder.exception()  # retrieved here; re-raised above when it mattered
        feeder.cancel()
    await child.wait()
    return stdout


async def _kill_tree_windows(pid: int) -> None:
    """``taskkill /T`` ends the process and every descendant."""
    taskkill = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "taskkill.exe"
    try:
        killer = await asyncio.create_subprocess_exec(
            str(taskkill),
            "/F",
            "/T",
            "/PID",
            str(pid),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await killer.wait()
    except OSError:
        log.warning("taskkill failed; killing only the direct child")


def _kill_group_posix(pid: int) -> None:
    """SIGKILL the child's process group (its pid: the child leads its own session)."""
    if sys.platform == "win32":
        return
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        log.debug("process group already gone")
    except OSError as exc:
        # macOS refuses with EPERM when the leader is a zombie.
        log.debug("killpg failed: %s", type(exc).__name__)


async def kill_tree(child: Child) -> None:
    """Kill the child and everything it started. Never raises ``OSError``.

    Called only on timeout, cancel or an output cap, never after a normal exit,
    so a reaped leader's reused pid is never signalled on the success path.
    """
    if IS_WINDOWS:
        if child.poll() is None:
            await _kill_tree_windows(child.pid)
            try:
                child.kill()
            except OSError as exc:  # already gone is fine: taskkill got it
                log.debug("kill after taskkill: %s", type(exc).__name__)
    else:
        _kill_group_posix(child.pid)
    try:
        await asyncio.wait_for(child.wait(), REAP_TIMEOUT_S)
    except TimeoutError:
        log.warning("killed child did not exit within %.0fs", REAP_TIMEOUT_S)
