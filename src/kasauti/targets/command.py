"""The ``command`` target: case input as JSON on stdin, one JSON value on stdout.

The child is started without a shell. It sees only the variables named in
``TargetSpec.env`` plus ``BASE_ENV_VARS``, the minimum a process needs to start
on Windows, macOS and Linux. Stderr goes to the null device: it is drained by
the OS and never read, stored or logged. On timeout the whole process tree is
killed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import signal
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets.envelope import build_output, elapsed_ms, error_output, now, preview

log = logging.getLogger("kasauti.targets.command")

# Variables passed to every child so it can start: executable lookup, the Windows
# system root and shell, temp dirs, home and locale. Nothing else leaks through.
BASE_ENV_VARS: tuple[str, ...] = (
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
)
_IS_WINDOWS = sys.platform == "win32"
# How long to wait for a killed tree to be reaped before giving up on it.
_REAP_TIMEOUT_S = 5.0


class EmptyCommandError(Exception):
    """The ``run`` line holds no command."""


def build_child_env(allowed: list[str], source: Mapping[str, str] | None = None) -> dict[str, str]:
    """The child environment: base variables plus the allowed names, if set."""
    env_source = os.environ if source is None else source
    if _IS_WINDOWS and source is None:
        # Windows variable names are case-insensitive; os.environ keys are upper case.
        names = {n.upper() for n in (*BASE_ENV_VARS, *allowed)}
    else:
        names = {*BASE_ENV_VARS, *allowed}
    return {k: v for k, v in env_source.items() if k in names}


def split_command(run: str) -> list[str]:
    """``shlex.split``. On Windows backslash is not an escape, so paths survive;
    quoting rules are otherwise the same POSIX rules on every OS."""
    if _IS_WINDOWS:
        lexer = shlex.shlex(run, posix=True)
        lexer.whitespace_split = True
        lexer.escape = ""
        lexer.commenters = ""
        return list(lexer)
    return shlex.split(run)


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
    """SIGKILL the child's process group, even if the leader already exited."""
    if sys.platform == "win32":
        return
    # The child leads its own session, so its group id is its pid.
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        log.debug("process group already gone")
    except OSError as exc:
        # macOS refuses with EPERM when the leader is a zombie.
        log.debug("killpg failed: %s", type(exc).__name__)


async def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill the child and everything it started. Never raises OSError.

    On Windows ``taskkill /T`` needs the leader alive to find its descendants;
    a grandchild orphaned by an exited leader cannot be found there.
    """
    if sys.platform == "win32":
        if proc.returncode is None:
            await _kill_tree_windows(proc.pid)
            try:
                proc.kill()
            except OSError as exc:  # already gone is fine: taskkill got it
                log.debug("kill after taskkill: %s", type(exc).__name__)
    else:
        _kill_group_posix(proc.pid)
    try:
        await asyncio.wait_for(proc.wait(), _REAP_TIMEOUT_S)
    except TimeoutError:
        log.warning("killed child did not exit within %.0fs", _REAP_TIMEOUT_S)


class CommandTarget:
    def __init__(self, spec: TargetSpec, cwd: Path) -> None:
        self._spec = spec
        self._cwd = cwd
        self._run = spec.run or ""

    async def _start(self) -> asyncio.subprocess.Process:
        argv = split_command(self._run)
        if not argv:
            raise EmptyCommandError
        extra: dict[str, Any] = {}
        if _IS_WINDOWS:
            extra["creationflags"] = 0x00000200  # CREATE_NEW_PROCESS_GROUP
        else:
            extra["start_new_session"] = True
        return await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(self._cwd),
            env=build_child_env(self._spec.env),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **extra,
        )

    async def _start_or_reason(self) -> asyncio.subprocess.Process | str:
        """The started child, or a short reason it could not start."""
        try:
            return await self._start()
        except EmptyCommandError:
            return "could not start command: empty command"
        except ValueError:
            return "could not start command: run line does not parse (quotes or null byte)"
        except (OSError, NotImplementedError) as exc:
            reason = type(exc).__name__
            return f"could not start command: {reason} (check the executable and cwd)"

    async def call(self, case: Case, trial: int) -> CaseOutput:
        start = now()
        try:
            payload = json.dumps(case.input, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            message = f"case input is not JSON-serialisable: {type(exc).__name__}"
            return error_output(case, trial, message, elapsed_ms(start))
        proc = await self._start_or_reason()
        if isinstance(proc, str):
            return error_output(case, trial, proc, elapsed_ms(start))
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(payload), self._spec.timeout_s)
        except TimeoutError:
            await _kill_tree(proc)
            message = f"command timed out after {self._spec.timeout_s:g}s"
            return error_output(case, trial, message, elapsed_ms(start))
        except OSError as exc:
            await _kill_tree(proc)
            message = f"command I/O failed: {type(exc).__name__}"
            return error_output(case, trial, message, elapsed_ms(start))
        except asyncio.CancelledError:
            await _kill_tree(proc)
            raise
        latency = elapsed_ms(start)
        _kill_group_posix(proc.pid)  # reap background descendants left behind
        if proc.returncode != 0:
            return error_output(case, trial, f"command exited with code {proc.returncode}", latency)
        return _parse_stdout(case, trial, stdout, latency)

    async def aclose(self) -> None:
        return None


def _parse_stdout(case: Case, trial: int, stdout: bytes, latency: float) -> CaseOutput:
    text = stdout.decode("utf-8", errors="replace")
    try:
        raw = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return error_output(case, trial, f"stdout is not JSON: {preview(text)}", latency)
    return build_output(case, trial, raw, latency)
