"""Run a Windows ``.cmd`` or ``.bat`` file (``npx.cmd``) safely through ``cmd.exe``.

``CreateProcess`` cannot start a batch file itself, and ``subprocess`` quoting is
for C programs, not for ``cmd.exe``, which acts on ``& | < > ( ) % !`` and quotes.
So the line is built here: ``cmd.exe /d /v:off /s /c "<line>"``, where every
argument is first quoted the way a C runtime reads it back, then every
metacharacter (including the quotes) is caret-escaped twice: once for the
``cmd /c`` parse and once for the batch file's own parse of ``%*``. No quote ever
opens a region that ``cmd.exe`` would treat specially, so no argument can run a
command. The exact line is handed to ``CreateProcess`` unchanged, never through
``shell=True``.

Limits: arguments holding a line break or a null byte are refused (``cmd.exe``
ends a line there), as is a line longer than ``CMD_MAX_LINE``. Shims are
expected to forward ``%*``; a batch file that enables delayed expansion itself,
or splits ``%1`` with ``call``, may see ``!`` or spaces differently.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from kasauti.targets.child import CREATE_NEW_PROCESS_GROUP, Child

log = logging.getLogger("kasauti.targets.winshim")

# cmd.exe silently truncates a command line longer than this many characters.
CMD_MAX_LINE = 8191
# How often a shim's exit is polled; polling keeps no thread blocked on it.
POLL_INTERVAL_S = 0.02
_META = re.compile(r'([()\][%!^"`<>&|;, *?])')
_FORBIDDEN = re.compile(r"[\r\n\0]")


class UnsafeShimArgumentError(Exception):
    """An argument or the command line cannot be passed through ``cmd.exe`` intact."""


def _escape_meta(text: str) -> str:
    return _META.sub(r"^\1", text)


def _quote_arg(arg: str) -> str:
    """Quote ``arg`` so a C runtime parses it back unchanged."""
    escaped = re.sub(r'(\\*)"', r'\1\1\\"', arg)
    escaped = re.sub(r"(\\*)\Z", r"\1\1", escaped, count=1)
    return f'"{escaped}"'


def cmd_command_line(exe: str, args: list[str]) -> str:
    """The quoted operand of ``cmd.exe /c`` that runs ``exe`` with ``args``."""
    if any(_FORBIDDEN.search(text) for text in (exe, *args)):
        raise UnsafeShimArgumentError("a cmd shim argument holds a line break or null byte")
    parts = [_escape_meta(f'"{exe}"')]
    parts.extend(_escape_meta(_escape_meta(_quote_arg(arg))) for arg in args)
    return '"' + " ".join(parts) + '"'


def _cmd_exe() -> str:
    return str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "cmd.exe")


def shim_line(exe: str, args: list[str]) -> str:
    """The full ``CreateProcess`` command line; refuses one ``cmd.exe`` would truncate."""
    line = f'"{_cmd_exe()}" /d /v:off /s /c {cmd_command_line(exe, args)}'
    if len(line) > CMD_MAX_LINE:
        raise UnsafeShimArgumentError(f"the cmd shim line exceeds CMD_MAX_LINE ({CMD_MAX_LINE})")
    return line


def _discard(*handles: object) -> None:
    """Close transports or pipe handles left over from a failed start."""
    for handle in handles:
        close = getattr(handle, "close", None)
        if close is not None:
            with contextlib.suppress(OSError):
                close()


async def spawn_shim(exe: str, args: list[str], cwd: Path, env: dict[str, str]) -> Child:
    """Start ``exe`` through ``cmd.exe`` with asyncio pipes. Windows only."""
    if sys.platform != "win32":
        raise OSError("cmd shims run only on Windows")
    from asyncio import windows_utils  # noqa: PLC0415 - the module exists only on Windows

    popen = windows_utils.Popen(
        shim_line(exe, args),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        cwd=str(cwd),
        env=env,
        creationflags=CREATE_NEW_PROCESS_GROUP,
    )
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    read_pipe: asyncio.BaseTransport | None = None
    try:
        reading, _ = await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), popen.stdout
        )
        read_pipe = reading
        write_pipe, _ = await loop.connect_write_pipe(asyncio.Protocol, popen.stdin)
    except BaseException:
        with contextlib.suppress(OSError):
            popen.kill()
        _discard(read_pipe, popen.stdin, popen.stdout)
        raise

    async def feed(data: bytes) -> None:
        write_pipe.write(data)
        write_pipe.close()

    async def wait() -> int:
        # No event exists for a Popen exit; a blocking wait would pin a thread instead.
        while (code := popen.poll()) is None:  # noqa: ASYNC110
            await asyncio.sleep(POLL_INTERVAL_S)
        return code

    def close() -> None:
        reading.close()
        write_pipe.close()

    return Child(popen.pid, reader, feed, wait, popen.poll, popen.kill, close)
