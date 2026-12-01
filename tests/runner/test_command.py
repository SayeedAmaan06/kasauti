"""Command target: JSON over stdin and stdout, timeouts, stderr and the env allowlist."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kasauti.models import Case, TargetSpec
from kasauti.targets import proc
from kasauti.targets.command import (
    BASE_ENV_VARS,
    UTF8_ENV,
    CommandTarget,
    build_child_env,
    expand_python,
)
from kasauti.targets.factory import make_target

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
CASE = Case(id="c1", input={"a": 2, "b": 3, "op": "add"})


def _quote(path: str) -> str:
    return f'"{path}"' if sys.platform == "win32" else shlex.quote(path)


def _script(tmp_path: Path, body: str, name: str = "child.py") -> str:
    script = tmp_path / name
    script.write_text(body, encoding="utf-8", newline="\n")
    return f"{_quote(sys.executable)} {_quote(str(script))}"


def _target(run: str, cwd: Path, **kw: object) -> CommandTarget:
    target = make_target(TargetSpec(type="command", run=run, **kw), cwd)  # type: ignore[arg-type]
    assert isinstance(target, CommandTarget)
    return target


async def test_toy_target_round_trip() -> None:
    target = _target(f"{_quote(sys.executable)} toy_target.py", FIXTURES)
    out = await target.call(CASE, 0)
    assert out.error is None
    assert out.output == {"answer": 5}
    assert out.case_id == "c1"
    assert out.trial == 0
    assert out.latency_ms > 0
    await target.aclose()


# Generous: a timeout is this many times what a two-level Python start took just now.
STARTUP_SLACK = 10
# How long a killed process may take to disappear before the test calls it alive.
DEATH_DEADLINE_S = 30.0
STILL_ACTIVE = 259


def _alive(pid: int) -> bool:
    """Whether process ``pid`` still runs (a reaped or exited process does not)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():  # Linux: a zombie (state Z) answers kill(pid, 0) but is dead
        try:
            return stat.read_text(encoding="utf-8").rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _dies_within(pid: int, seconds: float) -> bool:
    """Poll until ``pid`` is gone (the event), giving up after ``seconds``."""
    deadline = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def _nested_start_seconds(tmp_path: Path) -> float:
    """Wall time for Python to start a Python child, measured on this machine now."""
    script = tmp_path / "calibrate.py"
    script.write_text(
        "import subprocess, sys\nsubprocess.run([sys.executable, '-c', 'pass'], check=True)\n",
        encoding="utf-8",
        newline="\n",
    )
    started = time.perf_counter()
    subprocess.run([sys.executable, str(script)], check=True)
    return time.perf_counter() - started


async def test_timeout_sets_error_and_kills_process_tree(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    grandchild = tmp_path / "grandchild.py"
    grandchild.write_text(
        "import os, sys, time\nfrom pathlib import Path\n"
        "Path(sys.argv[1] + '.tmp').write_text(str(os.getpid()), encoding='utf-8')\n"
        "os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n"
        "time.sleep(600)\n",
        encoding="utf-8",
        newline="\n",
    )
    argv = [sys.executable, str(grandchild), str(pid_file)]
    # The parent waits for the grandchild's pid file, so the call can only time out
    # once the whole tree exists; the timeout scales with how slow starting it is now.
    parent = _script(
        tmp_path,
        "import subprocess, time\nfrom pathlib import Path\n"
        f"subprocess.Popen({argv!r})\n"
        f"while not Path({str(pid_file)!r}).exists():\n    time.sleep(0.02)\n"
        "time.sleep(600)\n",
    )
    timeout = max(6.0, STARTUP_SLACK * _nested_start_seconds(tmp_path))
    target = _target(parent, tmp_path, timeout_s=timeout, retries=0)
    out = await target.call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "timed out" in out.error
    assert pid_file.exists(), "grandchild never started; the test proves nothing"
    pid = int(pid_file.read_text(encoding="utf-8"))
    assert _dies_within(pid, DEATH_DEADLINE_S), "grandchild still running after timeout"


async def test_non_json_stdout_becomes_error_with_first_200_chars(tmp_path: Path) -> None:
    run = _script(tmp_path, "import sys\nsys.stdout.write('N' * 150 + 'M' * 300)\n")
    out = await _target(run, tmp_path).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "N" * 150 + "M" * 50 in out.error
    assert "M" * 51 not in out.error


async def test_non_json_stdout_after_a_clean_exit_is_not_retried_and_says_so(
    tmp_path: Path,
) -> None:
    runs = tmp_path / "runs.txt"
    body = (
        "from pathlib import Path\n"
        f"p = Path({str(runs)!r})\n"
        "p.write_text(p.read_text() + 'x' if p.exists() else 'x')\n"
        "print('<html>502 Bad Gateway</html>')\n"
    )
    out = await _target(_script(tmp_path, body), tmp_path, retries=2).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert out.error.startswith("stdout is not JSON (not retried")
    assert "502 Bad Gateway" in out.error
    assert runs.read_text() == "x"


async def test_stderr_is_never_stored(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    secret = "sk-stderr-secret-123"
    run = _script(
        tmp_path,
        "import sys, json\n"
        f"sys.stderr.write({secret!r} * 10000)\n"
        "sys.stdout.write(json.dumps({'ok': True}))\n",
    )
    caplog.set_level("DEBUG")
    out = await _target(run, tmp_path).call(CASE, 0)
    assert out.error is None
    assert out.output == {"ok": True}
    assert secret not in out.model_dump_json()
    assert secret not in caplog.text

    failing = _script(tmp_path, f"import sys\nsys.stderr.write({secret!r})\nsys.exit(3)\n", "f.py")
    bad = await _target(failing, tmp_path).call(CASE, 0)
    assert bad.error is not None
    assert "3" in bad.error
    assert secret not in bad.error
    assert secret not in caplog.text


async def test_child_sees_only_allowlisted_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KASAUTI_ALLOWED_VAR", "visible")
    monkeypatch.setenv("KASAUTI_SECRET_VAR", "hidden")
    run = _script(tmp_path, "import os, json\nprint(json.dumps(dict(os.environ)))\n")
    out = await _target(run, tmp_path, env=["KASAUTI_ALLOWED_VAR"]).call(CASE, 0)
    assert out.error is None
    seen = {k.upper(): v for k, v in out.output.items()}
    assert seen["KASAUTI_ALLOWED_VAR"] == "visible"
    assert "KASAUTI_SECRET_VAR" not in seen
    allowed = {n.upper() for n in (*BASE_ENV_VARS, *UTF8_ENV)} | {"KASAUTI_ALLOWED_VAR"}
    unexpected = {k for k in seen if k not in allowed and not k.startswith("__CF")}
    assert unexpected == set()


def test_build_child_env_filters_source() -> None:
    source = {"PATH": "/bin", "SECRET": "x", "WANTED": "y", "HOME": "/h"}
    env = build_child_env(["WANTED", "ABSENT"], source)
    assert env == {"PATH": "/bin", "WANTED": "y", "HOME": "/h", **UTF8_ENV}


async def test_missing_executable_is_an_error(tmp_path: Path) -> None:
    out = await _target("kasauti-no-such-binary-xyz --flag", tmp_path).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "could not start" in out.error


async def test_empty_command_is_an_error(tmp_path: Path) -> None:
    out = await _target("   ", tmp_path).call(CASE, 0)
    assert out.output is None
    assert out.error == "could not start command: empty command"


DEVANAGARI = "नमस्ते दुनिया"
KANNADA = "ನಮಸ್ಕಾರ ಜಗತ್ತು"
# The child reads stdin and writes stdout with the platform's default encodings,
# as an ordinary script does.
ECHO_CHILD = (
    "import json, sys\n"
    "data = json.loads(sys.stdin.read())\n"
    f"print(json.dumps({{'echo': data['text'], 'kannada': {KANNADA!r}}}, ensure_ascii=False))\n"
)


@pytest.mark.parametrize("text", [DEVANAGARI, KANNADA])
async def test_non_ascii_input_and_output_survive(tmp_path: Path, text: str) -> None:
    run = _script(tmp_path, ECHO_CHILD)
    out = await _target(run, tmp_path, retries=0).call(Case(id="u", input={"text": text}), 0)
    assert out.error is None
    assert out.output == {"echo": text, "kannada": KANNADA}


def test_child_env_forces_utf8_and_the_allowlist_wins() -> None:
    env = build_child_env([], {"PATH": "/bin", "PYTHONIOENCODING": "latin-1"})
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"
    passed = build_child_env(["PYTHONIOENCODING"], {"PYTHONIOENCODING": "latin-1"})
    assert passed["PYTHONIOENCODING"] == "latin-1"
    assert passed["PYTHONUTF8"] == "1"


async def test_stdout_that_is_not_utf8_is_an_error(tmp_path: Path) -> None:
    body = "import sys\nsys.stdout.buffer.write('{\"t\": \"caf\\u00e9\"}'.encode('cp1252'))\n"
    run = _script(tmp_path, body)
    out = await _target(run, tmp_path, retries=0).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "UTF-8" in out.error


async def test_python_token_runs_the_current_interpreter(tmp_path: Path) -> None:
    body = "import json, sys\nprint(json.dumps({'exe': sys.executable}))\n"
    (tmp_path / "exe.py").write_text(body, encoding="utf-8", newline="\n")
    out = await _target("{python} exe.py", tmp_path, retries=0).call(CASE, 0)
    assert out.error is None
    assert Path(out.output["exe"]).name.lower().startswith("python")


def _spaced_python(tmp_path: Path) -> Path:
    """A working interpreter at a path holding a space."""
    spaced = tmp_path / "py dir"
    spaced.mkdir()
    exe = Path(sys.executable)
    target = spaced / exe.name
    if sys.platform != "win32":
        target.symlink_to(exe)
        return target
    cfg = Path(sys.prefix) / "pyvenv.cfg"
    if not cfg.is_file():
        pytest.skip("needs a virtual environment to copy the interpreter launcher")
    shutil.copy2(exe, target)
    shutil.copy2(cfg, spaced / "pyvenv.cfg")
    return target


async def test_python_token_is_one_argument_for_a_path_with_a_space(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spaced = _spaced_python(tmp_path)
    monkeypatch.setattr(sys, "executable", str(spaced))
    out = await _target("{python} toy_target.py", FIXTURES, retries=0).call(CASE, 0)
    assert out.error is None
    assert out.output == {"answer": 5}


def test_expand_python_replaces_whole_arguments_only() -> None:
    exe = "/opt/my python/bin/python3"
    argv = expand_python(["{python}", "-c", "print('{python}')", "{python}x"], exe)
    assert argv == [exe, "-c", "print('{python}')", "{python}x"]


async def test_the_fixture_suite_uses_the_python_token() -> None:
    from kasauti.config import load_config

    config = load_config(FIXTURES / "kasauti.yaml")
    run = config.suites[0].target.run
    assert run == "{python} toy_target.py"
    out = await _target(run, FIXTURES, retries=0).call(CASE, 0)
    assert out.output == {"answer": 5}


async def test_envelope_moves_trace_and_cost(tmp_path: Path) -> None:
    payload = {
        "answer": 1,
        "_kasauti": {"trace": [{"kind": "tool_call", "name": "lookup"}], "cost_usd": 0.25},
    }
    run = _script(tmp_path, f"import json\nprint(json.dumps({payload!r}))\n")
    out = await _target(run, tmp_path).call(CASE, 0)
    assert out.error is None
    assert out.output == {"answer": 1}
    assert out.cost_usd == 0.25
    assert [e.name for e in out.trace] == ["lookup"]


async def test_bad_envelope_is_an_error(tmp_path: Path) -> None:
    payload = json.dumps({"answer": 1, "_kasauti": {"trace": [{"kind": "nope"}]}})
    run = _script(tmp_path, f"print({payload!r})\n")
    out = await _target(run, tmp_path).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "_kasauti" in out.error


async def test_normal_exit_signals_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kills: list[int] = []
    real_kill_tree = proc.kill_tree

    async def spy(child: proc.Child) -> None:
        kills.append(child.pid)
        await real_kill_tree(child)

    monkeypatch.setattr(proc, "kill_tree", spy)
    if sys.platform != "win32":
        monkeypatch.setattr(proc.os, "killpg", lambda *a: kills.append(-1))
    ok = _script(tmp_path, "import json\nprint(json.dumps({'ok': 1}))\n")
    assert (await _target(ok, tmp_path).call(CASE, 0)).error is None
    failing = _script(tmp_path, "import sys\nsys.exit(2)\n", "f.py")
    assert (await _target(failing, tmp_path, retries=0).call(CASE, 0)).error is not None
    assert kills == []


async def test_timeout_still_kills_the_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kills: list[int] = []
    real_kill_tree = proc.kill_tree

    async def spy(child: proc.Child) -> None:
        kills.append(child.pid)
        await real_kill_tree(child)

    monkeypatch.setattr(proc, "kill_tree", spy)
    run = _script(tmp_path, "import time\ntime.sleep(60)\n")
    out = await _target(run, tmp_path, timeout_s=0.5, retries=0).call(CASE, 0)
    assert out.error is not None
    assert len(kills) == 1


async def test_cancelled_call_kills_child_and_propagates(tmp_path: Path) -> None:
    run = _script(tmp_path, "import time\ntime.sleep(60)\n")
    task = asyncio.create_task(_target(run, tmp_path, timeout_s=30).call(CASE, 0))
    await asyncio.sleep(0.5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
