"""The ``command`` target: case input as JSON on stdin, one JSON value on stdout.

The ``run`` line is split into arguments (``split_command``), then every
argument that is exactly ``{python}`` is replaced by ``sys.executable``, the
interpreter running Kasauti, as one argument (a path with spaces stays whole),
before the executable is resolved. The rule is whole arguments only: a
``{python}`` inside a longer argument, such as ``-c "print('{python}')"``, is
passed to the child unchanged. A bare ``python`` still works where one is on
the child's PATH.

The child is started without a shell (``proc.spawn``). It sees only the
variables named in ``TargetSpec.env`` plus ``BASE_ENV_VARS``, the minimum a
process needs to start on Windows, macOS and Linux, plus ``UTF8_ENV``. Stdin is
ASCII-escaped JSON, so it reads the same under any locale encoding, and stdout
must be UTF-8: anything else is an error naming the encoding, never a silent
replacement. Stderr goes to the null device: it is drained by the OS and never
read, stored or logged. Stdout is read up to ``MAX_STDOUT_BYTES``. On timeout,
cancel or an oversized stdout the whole process tree is killed; after a normal
exit nothing is signalled. Background processes a command starts can therefore
outlive a successful run, holding the allowlisted environment variables
(secrets included), by design. A timeout or a non-zero exit is retried up to
``TargetSpec.retries`` times; a clean exit with stdout that is not JSON is not
retried, and its error says so.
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
# Set on every child after the allowlist, so a Python child reads stdin and writes
# stdout as UTF-8 on every OS (Windows would otherwise use the ANSI code page). A
# value the spec's ``env`` allowlist passes through from the parent wins.
UTF8_ENV: dict[str, str] = {"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
# The token in a ``run`` line that stands for the interpreter running Kasauti.
INTERPRETER_PLACEHOLDER = "{python}"
# Start of the error for a clean exit whose stdout is not JSON. Such a run is never
# retried (a transient such as a gateway error page must be retried by the command).
NOT_JSON_PREFIX = "stdout is not JSON (not retried: the command exited 0)"
# Largest stdout read from one command run. Past it the tree is killed and the
# call is an error naming this cap.
MAX_STDOUT_BYTES = 10 * 1024 * 1024
_IS_WINDOWS = sys.platform == "win32"


class EmptyCommandError(Exception):
    """The ``run`` line holds no command."""


def build_child_env(allowed: list[str], source: Mapping[str, str] | None = None) -> dict[str, str]:
    """The child environment: base variables, ``UTF8_ENV``, then the allowed names, if set."""
    env_source = os.environ if source is None else source
    upper = _IS_WINDOWS and source is None
    if upper:
        # Windows variable names are case-insensitive; os.environ keys are upper case.
        base = {n.upper() for n in BASE_ENV_VARS}
        passed = {n.upper() for n in allowed}
    else:
        base, passed = set(BASE_ENV_VARS), set(allowed)
    env = {k: v for k, v in env_source.items() if k in base}
    env.update(UTF8_ENV)
    env.update({k: v for k, v in env_source.items() if k in passed})
    return env


def expand_python(argv: list[str], executable: str) -> list[str]:
    """``argv`` with every argument that is exactly ``{python}`` replaced by ``executable``."""
    return [executable if arg == INTERPRETER_PLACEHOLDER else arg for arg in argv]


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
            argv = expand_python(split_command(self._run), sys.executable)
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
            # ASCII-escaped: the child decodes it correctly whatever its stdin encoding.
            payload = json.dumps(case.input, ensure_ascii=True).encode("ascii")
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
    try:
        text = stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        message = f"stdout is not valid UTF-8 (invalid byte at offset {exc.start}); print UTF-8"
        return error_output(case, trial, message, latency)
    try:
        raw = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        # Deliberately not retried: a command that exits 0 with non-JSON stdout is
        # usually a deterministic bug, and retrying it would only triple its cost.
        message = f"{NOT_JSON_PREFIX}: {preview(text)}"
        return error_output(case, trial, message, latency)
    return build_output(case, trial, raw, latency)
