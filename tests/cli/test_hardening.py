"""Security hardening of the command line: held-back variables, the base child, git, out dirs."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from kasauti import ci as ci_module
from kasauti.ci import (
    CiOptions,
    CiOutcome,
    _child_env,
    _run_base,
    _run_child,
    _token_held_back,
)
from kasauti.cli import app
from kasauti.commands_comment import write_verdict_output
from kasauti.files import CliError, refuse_symlinked_dir
from kasauti.manifest import git_sha
from kasauti.models import Verdict

HELD = (
    "GITHUB_TOKEN",
    "GITHUB_ENV",
    "GITHUB_PATH",
    "GITHUB_OUTPUT",
    "GITHUB_STATE",
    "GITHUB_STEP_SUMMARY",
    "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
    "ACTIONS_RUNTIME_TOKEN",
)


@pytest.fixture
def ci_secrets(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    values = {name: f"value-of-{name.lower()}" for name in HELD}
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("KASAUTI_KEEP_ME", "kept")
    return values


def test_held_back_variables_leave_the_environment_during_the_run(
    ci_secrets: dict[str, str],
) -> None:
    with _token_held_back() as token:
        seen = {name: os.environ.get(name) for name in HELD}
        child = _child_env()

    assert token == ci_secrets["GITHUB_TOKEN"]
    assert seen == dict.fromkeys(HELD)
    assert not set(HELD) & set(child)
    assert child["KASAUTI_KEEP_ME"] == "kept"
    assert {name: os.environ[name] for name in HELD} == ci_secrets


def test_held_back_variables_come_back_after_an_exception(ci_secrets: dict[str, str]) -> None:
    with pytest.raises(RuntimeError), _token_held_back():
        raise RuntimeError("boom")

    assert {name: os.environ[name] for name in HELD} == ci_secrets


def test_the_child_env_drops_held_back_names_even_outside_the_context(
    ci_secrets: dict[str, str],
) -> None:
    env = _child_env()

    assert not set(HELD) & set(env)
    assert env["KASAUTI_KEEP_ME"] == "kept"


def test_the_base_child_never_sees_held_back_variables(
    ci_secrets: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake(argv: list[str], cwd: Path, env: dict[str, str], timeout_s: float) -> tuple[int, str]:
        seen.update(argv=argv, env=env, cwd=cwd)
        return 2, "kasauti: error: stop here\n"

    monkeypatch.setattr(ci_module, "_run_child", fake)

    with _token_held_back(), pytest.raises(CliError, match="stop here"):
        _run_base(
            tmp_path / "k.yaml",
            "toy",
            tmp_path,
            out=tmp_path / "b.json",
            cache_dir=tmp_path,
            opts=CiOptions(),
        )

    env = seen["env"]
    assert isinstance(env, dict)
    assert not set(HELD) & set(env)
    assert seen["argv"][:4] == [sys.executable, "-P", "-m", "kasauti"]


def test_the_child_gets_no_stdin_and_capped_stderr(tmp_path: Path) -> None:
    script = (
        "import sys\n"
        "sys.stderr.write('stdin:' + repr(sys.stdin.read()) + '\\n')\n"
        "sys.stderr.write('x' * 2_000_000)\n"
        "sys.stderr.write('\\nkasauti: error: last line\\n')\n"
    )

    code, stderr = _run_child([sys.executable, "-c", script], tmp_path, dict(os.environ), 60.0)

    assert code == 0
    assert len(stderr) <= ci_module.MAX_CHILD_STDERR_BYTES
    assert stderr.rstrip().endswith("kasauti: error: last line")


def test_the_child_stdin_is_empty(tmp_path: Path) -> None:
    script = "import sys\nsys.stderr.write('stdin:' + repr(sys.stdin.read()))\n"

    _, stderr = _run_child([sys.executable, "-c", script], tmp_path, dict(os.environ), 60.0)

    assert stderr == "stdin:''"


def _tree_scripts(tmp_path: Path) -> tuple[str, Path, Path]:
    """A parent that starts a beating grandchild, then sleeps once the grandchild beats.

    Sleeping only after the first beat means a slow start cannot make a test pass by
    stopping the parent before there is anything to kill.
    """
    beat, ready = tmp_path / "beat.txt", tmp_path / "ready.txt"
    grandchild = (
        "import time, pathlib\n"
        f"p = pathlib.Path({str(beat)!r})\n"
        "while True:\n"
        "    with p.open('a') as f: f.write('.')\n"
        "    time.sleep(0.05)\n"
    )
    parent = (
        "import pathlib, subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
        f"while not pathlib.Path({str(beat)!r}).exists(): time.sleep(0.05)\n"
        f"pathlib.Path({str(ready)!r}).touch()\n"
        "time.sleep(600)\n"
    )
    return parent, beat, ready


def _assert_stopped(beat: Path) -> None:
    size = beat.stat().st_size
    time.sleep(0.6)
    assert beat.stat().st_size == size


# How long the tree may take to start, and the timeout that then runs out.
TREE_START_LIMIT_S = 60.0
SHORT_TIMEOUT_S = 0.5


def test_a_timed_out_child_is_killed_with_its_children(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent, beat, ready = _tree_scripts(tmp_path)
    real_wait_for = asyncio.wait_for
    child_waits: list[float | None] = []

    async def ready_then_short(awaitable: Any, timeout: float | None) -> Any:  # noqa: ASYNC109
        """The child's wait times out shortly after the tree is ready, not at a fixed 10 s."""
        if child_waits:  # later waits (reaping the killed tree) run as written
            return await real_wait_for(awaitable, timeout)
        child_waits.append(timeout)
        deadline = time.monotonic() + TREE_START_LIMIT_S
        while not ready.exists() and time.monotonic() < deadline:  # noqa: ASYNC110 - a file
            await asyncio.sleep(0.05)
        return await real_wait_for(awaitable, SHORT_TIMEOUT_S)

    monkeypatch.setattr(asyncio, "wait_for", ready_then_short)

    code, _ = _run_child([sys.executable, "-c", parent], tmp_path, dict(os.environ), 10.0)

    assert child_waits == [10.0]
    assert code is None
    assert ready.exists(), "the grandchild never started within the timeout"
    _assert_stopped(beat)


def test_a_cancelled_child_is_killed_with_its_children(tmp_path: Path) -> None:
    parent, beat, ready = _tree_scripts(tmp_path)

    async def scenario() -> None:
        with tempfile.TemporaryFile() as err:
            argv = [sys.executable, "-c", parent]
            task = asyncio.create_task(
                ci_module._run_child_async(argv, tmp_path, dict(os.environ), 600.0, err)
            )
            deadline = time.monotonic() + 60.0
            while not ready.exists() and time.monotonic() < deadline:  # noqa: ASYNC110 - a file
                await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(scenario())

    assert ready.exists(), "the grandchild never started"
    _assert_stopped(beat)


def test_a_base_run_timeout_is_one_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ci_module, "_run_child", lambda *_a: (None, ""))

    with pytest.raises(CliError, match="longer than"):
        _run_base(
            tmp_path / "k.yaml",
            "toy",
            tmp_path,
            out=tmp_path / "b.json",
            cache_dir=tmp_path,
            opts=CiOptions(),
        )


@pytest.mark.skipif(sys.platform != "win32", reason="Windows searches the current directory")
def test_git_is_never_taken_from_the_current_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran.txt"
    (tmp_path / "git.bat").write_text(f'@echo off\r\necho ran> "{marker}"\r\necho planted\r\n')
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(empty))
    # Some shells set this, which hides the bug; a CI runner does not.
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    monkeypatch.setenv("GITHUB_SHA", "from-env")

    assert git_sha(tmp_path) == "from-env"
    assert not marker.exists()


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot make symlinks")


def test_a_symlinked_out_dir_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    _symlink(work / "out", elsewhere)
    monkeypatch.chdir(work)

    with pytest.raises(CliError, match="symlink"):
        refuse_symlinked_dir(Path("out"))
    with pytest.raises(CliError, match="symlink"):
        refuse_symlinked_dir(Path("out") / "deeper")


def test_a_symlinked_parent_inside_the_working_directory_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    _symlink(work / ".kasauti", elsewhere)
    monkeypatch.chdir(work)

    with pytest.raises(CliError, match="symlink"):
        refuse_symlinked_dir(Path(".kasauti") / "out")


def test_a_plain_out_dir_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)

    refuse_symlinked_dir(Path(".kasauti") / "out")
    refuse_symlinked_dir(tmp_path / "abs" / "out")


@pytest.mark.parametrize(
    ("status", "command"), [("warn", "warning"), ("fail", "error"), ("error", "error")]
)
def test_ci_annotates_a_non_pass_verdict_under_actions(
    status: str, command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reason = "answer: 50% drop\r\nnext line"
    exit_code = {"warn": 0, "fail": 1, "error": 2}[status]
    verdict = Verdict(status=status, reasons=[reason, "second"], exit_code=exit_code)
    monkeypatch.setattr(
        "kasauti.cli.run_ci_job", lambda *_a: CiOutcome(verdict=verdict, text="report\n")
    )
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(app, ["ci", "--suite", "toy", "--base-dir", str(tmp_path)])

    assert result.exit_code == exit_code
    line = f"::{command} title=Kasauti::answer: 50%25 drop%0D%0Anext line\n"
    assert line in result.stdout


def test_ci_prints_no_annotation_for_pass_or_outside_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    passed = Verdict(status="pass", reasons=["ok"], exit_code=0)
    failed = Verdict(status="fail", reasons=["bad"], exit_code=1)
    outcomes = iter([passed, failed])
    monkeypatch.setattr(
        "kasauti.cli.run_ci_job", lambda *_a: CiOutcome(verdict=next(outcomes), text="r\n")
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    first = CliRunner().invoke(app, ["ci", "--suite", "t", "--base-dir", str(tmp_path)])
    monkeypatch.delenv("GITHUB_ACTIONS")
    second = CliRunner().invoke(app, ["ci", "--suite", "t", "--base-dir", str(tmp_path)])

    assert "::" not in first.stdout
    assert "::" not in second.stdout


def test_verdict_output_is_written_to_the_start_up_github_output(tmp_path: Path) -> None:
    out = tmp_path / "github_output"
    out.write_text("earlier=1\n", encoding="utf-8")

    warnings = write_verdict_output(str(out), "warn")

    assert warnings == []
    assert out.read_text(encoding="utf-8") == "earlier=1\nverdict=warn\n"
    assert write_verdict_output(None, "pass") == []
    assert write_verdict_output(str(tmp_path / "missing" / "x"), "pass")[0].startswith(
        "verdict output not written"
    )
