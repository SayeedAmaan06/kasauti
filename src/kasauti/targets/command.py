"""The ``command`` target: case input as JSON on stdin, one JSON value on stdout.

The child is started without a shell (``proc.spawn``). It sees only the
variables named in ``TargetSpec.env`` plus ``BASE_ENV_VARS``, the minimum a
process needs to start on Windows, macOS and Linux. Stderr goes to the null
device: it is drained by the OS and never read, stored or logged. Stdout is
read up to ``MAX_STDOUT_BYTES``. On timeout, cancel or an oversized stdout the
whole process tree is killed; after a normal exit nothing is signalled. A
timeout or a non-zero exit is retried up to ``TargetSpec.retries`` times.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path

from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets import proc
from kasauti.targets.envelope import build_output, elapsed_ms, error_output, now, preview
from kasauti.targets.retry import Attempt, Sleep, with_retries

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
# Largest stdout read from one command run. Past it the tree is killed and the
# call is an error naming this cap.
MAX_STDOUT_BYTES = 10 * 1024 * 1024
_IS_WINDOWS = sys.platform == "win32"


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


class CommandTarget:
    def __init__(self, spec: TargetSpec, cwd: Path, sleep: Sleep = asyncio.sleep) -> None:
        self._spec = spec
        self._cwd = cwd
        self._run = spec.run or ""
        self._sleep = sleep
        self._live: set[proc.Child] = set()
        self._closed = False

    async def _start(self) -> proc.Child | str:
        """The started child, or a short reason it could not start."""
        try:
            argv = split_command(self._run)
            if not argv:
                raise EmptyCommandError
            return await proc.spawn(argv, self._cwd, build_child_env(self._spec.env))
        except EmptyCommandError:
            return "could not start command: empty command"
        except ValueError:
            return "could not start command: run line does not parse (quotes or null byte)"
        except proc.UnsafeShimArgumentError as exc:
            return f"could not start command: {exc}"
        except proc.ExecutableNotFoundError:
            return "could not start command: executable not found on PATH or under cwd"
        except (OSError, NotImplementedError) as exc:
            reason = type(exc).__name__
            return f"could not start command: {reason} (check the executable and cwd)"

    async def _attempt(self, payload: bytes) -> Attempt[bytes]:
        """One run of the command: its stdout, or an error and whether to retry it."""
        if self._closed:
            return Attempt(error="command target is closed")
        child = await self._start()
        if isinstance(child, str):
            return Attempt(error=child)
        self._live.add(child)
        try:
            if self._closed:
                # aclose ran while the child was starting and could not see it.
                await proc.kill_tree(child)
                return Attempt(error="command target is closed")
            return await self._talk(child, payload)
        finally:
            self._live.discard(child)
            child.close()

    async def _talk(self, child: proc.Child, payload: bytes) -> Attempt[bytes]:
        timeout = self._spec.timeout_s
        try:
            stdout = await asyncio.wait_for(
                proc.exchange(child, payload, MAX_STDOUT_BYTES), timeout
            )
        except TimeoutError:
            await proc.kill_tree(child)
            return Attempt(error=f"command timed out after {timeout:g}s", retryable=True)
        except proc.OutputTooLargeError:
            await proc.kill_tree(child)
            return Attempt(error=f"command stdout exceeded MAX_STDOUT_BYTES ({MAX_STDOUT_BYTES})")
        except asyncio.CancelledError:
            await proc.kill_tree(child)
            raise
        except Exception as exc:
            # OSError and anything unexpected from the pipes: never leave the child running.
            await proc.kill_tree(child)
            return Attempt(error=f"command I/O failed: {type(exc).__name__}")
        code = child.poll()
        if code != 0:
            return Attempt(error=f"command exited with code {code}", retryable=True)
        return Attempt(value=stdout)

    async def call(self, case: Case, trial: int) -> CaseOutput:
        start = now()
        if self._closed:
            return error_output(case, trial, "command target is closed")
        try:
            payload = json.dumps(case.input, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            message = f"case input is not JSON-serialisable: {type(exc).__name__}"
            return error_output(case, trial, message, elapsed_ms(start))

        async def once() -> Attempt[bytes]:
            return await self._attempt(payload)

        result = await with_retries(once, self._spec.retries, self._sleep)
        latency = elapsed_ms(start)
        if result.error is not None or result.value is None:
            return error_output(case, trial, result.error or "command produced no output", latency)
        return _parse_stdout(case, trial, result.value, latency)

    async def aclose(self) -> None:
        """Refuse further calls and kill any child still running."""
        self._closed = True
        live = list(self._live)
        await asyncio.gather(*(proc.kill_tree(child) for child in live))


def _parse_stdout(case: Case, trial: int, stdout: bytes, latency: float) -> CaseOutput:
    text = stdout.decode("utf-8", errors="replace")
    try:
        raw = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return error_output(case, trial, f"stdout is not JSON: {preview(text)}", latency)
    return build_output(case, trial, raw, latency)
