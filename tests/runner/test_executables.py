"""Executable resolution: PATH and PATHEXT from the child env, cwd-relative paths, cmd shims."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest

from kasauti.models import Case, TargetSpec
from kasauti.targets import proc
from kasauti.targets.command import CommandTarget
from kasauti.targets.proc import resolve_executable
from kasauti.targets.winshim import UnsafeShimArgumentError, cmd_command_line, shim_line

CASE = Case(id="c1", input={"v": 1})
ECHO = (
    "import json, sys\n"
    "data = json.loads(sys.stdin.read())\n"
    "print(json.dumps({'argv': sys.argv[1:], 'input': data}))\n"
)
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="cmd shims exist on Windows")
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX lookup rules")


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def test_windows_lookup_uses_child_path_and_pathext(tmp_path: Path) -> None:
    tool = _touch(tmp_path / "bin" / "tool.cmd")
    env = {"PATH": f"{tmp_path / 'nothing'};{tmp_path / 'bin'}", "PATHEXT": ".exe;.cmd"}
    found = resolve_executable("tool", tmp_path, env, windows=True)
    assert found is not None
    assert Path(found) == tool


def test_windows_lookup_ignores_extensions_missing_from_child_pathext(tmp_path: Path) -> None:
    _touch(tmp_path / "bin" / "tool.cmd")
    env = {"PATH": str(tmp_path / "bin"), "PATHEXT": ".exe"}
    assert resolve_executable("tool", tmp_path, env, windows=True) is None


def test_windows_lookup_never_searches_the_current_directory(tmp_path: Path) -> None:
    _touch(tmp_path / "tool.exe")
    env = {"PATH": str(tmp_path / "bin"), "PATHEXT": ".exe"}
    assert resolve_executable("tool", tmp_path, env, windows=True) is None


def test_windows_explicit_extension_and_relative_path(tmp_path: Path) -> None:
    tool = _touch(tmp_path / "sub" / "tool.bat")
    env = {"PATHEXT": ".exe;.bat"}
    for name in ("sub/tool", "sub\\tool", "sub/tool.bat"):
        found = resolve_executable(name, tmp_path, env, windows=True)
        assert found is not None
        assert Path(found) == tool


def test_relative_path_entries_are_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _touch(tmp_path / "rel" / "tool.exe")
    monkeypatch.chdir(tmp_path)
    env = {"PATH": "rel;;.", "PATHEXT": ".exe"}
    assert resolve_executable("tool", tmp_path, env, windows=True) is None


def test_shim_line_refuses_line_breaks_and_overlong_lines() -> None:
    for bad in ("a\nb", "a\rb", "a\0b"):
        with pytest.raises(UnsafeShimArgumentError):
            cmd_command_line(r"C:\x\npx.cmd", [bad])
    with pytest.raises(UnsafeShimArgumentError, match="CMD_MAX_LINE"):
        shim_line(r"C:\x\npx.cmd", ["&" * 3000])
    assert "/d /v:off /s /c" in shim_line(r"C:\x\npx.cmd", ["ok"])


async def test_newline_in_shim_argument_is_an_error_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(argv: list[str], cwd: Path, env: dict[str, str]) -> object:
        raise UnsafeShimArgumentError("a cmd shim argument holds a line break or null byte")

    monkeypatch.setattr(proc, "spawn", refuse)
    out = await CommandTarget(TargetSpec(type="command", run="x"), tmp_path).call(CASE, 0)
    assert out.error is not None
    assert "line break" in out.error


def test_empty_name_and_absolute_windows_path(tmp_path: Path) -> None:
    tool = _touch(tmp_path / "abs" / "tool.exe")
    assert resolve_executable("", tmp_path, {}, windows=True) is None
    found = resolve_executable(str(tool.with_suffix("")), tmp_path / "x", {}, windows=True)
    assert found is not None
    assert Path(found) == tool


async def test_child_that_ignores_a_large_stdin_still_answers(tmp_path: Path) -> None:
    script = tmp_path / "early.py"
    script.write_text("print('{\"early\": true}')\n", encoding="utf-8", newline="\n")
    run = f'"{sys.executable}" early.py'.replace("\\", "/")
    target = CommandTarget(TargetSpec(type="command", run=run, retries=0), tmp_path)
    big = Case(id="big", input={"blob": "B" * 2_000_000})
    out = await target.call(big, 0)
    assert out.error is None, out.error
    assert out.output == {"early": True}


@posix_only
def test_posix_relative_path_resolves_against_cwd(tmp_path: Path) -> None:
    tool = _touch(tmp_path / "sub" / "tool")
    assert resolve_executable("sub/tool", tmp_path, {"PATH": ""}, windows=False) is None
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    assert resolve_executable("sub/tool", tmp_path, {"PATH": ""}, windows=False) == str(tool)


@posix_only
def test_posix_bare_name_uses_child_path(tmp_path: Path) -> None:
    tool = _touch(tmp_path / "bin" / "tool")
    tool.chmod(0o755)
    env = {"PATH": str(tmp_path / "bin")}
    assert resolve_executable("tool", tmp_path, env, windows=False) == str(tool)
    assert resolve_executable("tool", tmp_path, {"PATH": ""}, windows=False) is None


def _uncaret(text: str) -> str:
    """What one cmd.exe parse leaves of caret-escaped text."""
    return re.sub(r"\^(.)", r"\1", text)


def test_cmd_line_escapes_every_metacharacter() -> None:
    args = ["a b", 'q"t', "x&y|z", "100%", "", "tail\\"]
    line = cmd_command_line(r"C:\Program Files (x86)\x\npx.cmd", args)
    assert line.startswith('"')
    assert line.endswith('"')
    inner = line[1:-1]
    # Every metacharacter cmd.exe acts on is caret-escaped, quotes included, so cmd
    # never enters a quoted region and nothing is left for it to run.
    for meta in '&|<>()%!"':
        assert all(inner[i - 1] == "^" for i, ch in enumerate(inner) if ch == meta)
    # The cmd /c parse leaves the quoted program path; the batch parse of %* then
    # leaves C-runtime quoting, which node.exe reads back to the original args.
    assert _uncaret(inner).startswith(r'"C:\Program Files (x86)\x\npx.cmd" ')
    assert _uncaret(_uncaret(inner)).endswith('"a b" "q\\"t" "x&y|z" "100%" "" "tail\\\\"')


async def test_missing_executable_is_a_clear_error(tmp_path: Path) -> None:
    target = CommandTarget(TargetSpec(type="command", run="kasauti-no-such-exe-q1 --x"), tmp_path)
    out = await target.call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "could not start command" in out.error
    assert "not found" in out.error


def _launcher(tmp_path: Path, rel: str) -> Path:
    """A launcher at ``rel`` (no extension) that runs the echo script with its arguments."""
    script = tmp_path / "echo.py"
    script.write_text(ECHO, encoding="utf-8", newline="\n")
    if sys.platform == "win32":
        path = tmp_path / f"{rel}.cmd"
        path.parent.mkdir(parents=True, exist_ok=True)
        body = f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n'
        path.write_text(body, encoding="utf-8", newline="")
    else:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


async def test_relative_argv0_resolves_against_target_cwd(tmp_path: Path) -> None:
    _launcher(tmp_path, "sub/tool")
    target = CommandTarget(TargetSpec(type="command", run="sub/tool one", retries=0), tmp_path)
    out = await target.call(CASE, 0)
    assert out.error is None, out.error
    assert out.output == {"argv": ["one"], "input": {"v": 1}}


@windows_only
async def test_bare_cmd_shim_on_path_runs_with_quoted_arguments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _launcher(tmp_path, "bin/kasautinpx")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    canary = tmp_path / "pwned.txt"
    run = f'kasautinpx "a b" \'q"t\' "x&echo hi>{canary}" 100% ^caret (p) !bang!'
    target = CommandTarget(TargetSpec(type="command", run=run, retries=0), tmp_path / "bin")
    out = await target.call(CASE, 0)
    assert out.error is None, out.error
    expected = ["a b", 'q"t', f"x&echo hi>{canary}", "100%", "^caret", "(p)", "!bang!"]
    assert out.output == {"argv": expected, "input": {"v": 1}}
    assert not canary.exists()
    assert json.dumps(out.output)


@windows_only
async def test_shim_in_a_directory_with_spaces_and_parentheses(tmp_path: Path) -> None:
    _launcher(tmp_path, "Program Files (x86)/tool")
    run = '"Program Files (x86)/tool" "a b" x&y'
    target = CommandTarget(TargetSpec(type="command", run=run, retries=0), tmp_path)
    out = await target.call(CASE, 0)
    assert out.error is None, out.error
    assert out.output == {"argv": ["a b", "x&y"], "input": {"v": 1}}
