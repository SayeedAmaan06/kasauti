"""Command target: JSON over stdin and stdout, timeouts, stderr and the env allowlist."""

from __future__ import annotations

import asyncio
import json
import shlex
import sys
from pathlib import Path

import pytest

from kasauti.models import Case, TargetSpec
from kasauti.targets import proc
from kasauti.targets.command import BASE_ENV_VARS, CommandTarget, build_child_env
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


async def test_timeout_sets_error_and_kills_process_tree(tmp_path: Path) -> None:
    beat = tmp_path / "beat.txt"
    grandchild = tmp_path / "grandchild.py"
    grandchild.write_text(
        "import time, sys\n"
        "from pathlib import Path\n"
        "p = Path(sys.argv[1])\n"
        "while True:\n"
        "    with p.open('a', encoding='utf-8') as f:\n"
        "        f.write('x')\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
        newline="\n",
    )
    argv = [sys.executable, str(grandchild), str(beat)]
    parent = _script(
        tmp_path,
        f"import subprocess, time\nsubprocess.Popen({argv!r})\ntime.sleep(60)\n",
    )
    target = _target(parent, tmp_path, timeout_s=1.5, retries=0)
    out = await target.call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "timed out" in out.error
    assert beat.exists(), "grandchild never started; the test proves nothing"
    await asyncio.sleep(0.5)
    size_after_kill = beat.stat().st_size if beat.exists() else 0
    await asyncio.sleep(0.6)
    size_later = beat.stat().st_size if beat.exists() else 0
    assert size_later == size_after_kill, "grandchild still running after timeout"


async def test_non_json_stdout_becomes_error_with_first_200_chars(tmp_path: Path) -> None:
    run = _script(tmp_path, "import sys\nsys.stdout.write('N' * 150 + 'M' * 300)\n")
    out = await _target(run, tmp_path).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "N" * 150 + "M" * 50 in out.error
    assert "M" * 51 not in out.error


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
    allowed = {n.upper() for n in BASE_ENV_VARS} | {"KASAUTI_ALLOWED_VAR"}
    unexpected = {k for k in seen if k not in allowed and not k.startswith("__CF")}
    assert unexpected == set()


def test_build_child_env_filters_source() -> None:
    source = {"PATH": "/bin", "SECRET": "x", "WANTED": "y", "HOME": "/h"}
    env = build_child_env(["WANTED", "ABSENT"], source)
    assert env == {"PATH": "/bin", "WANTED": "y", "HOME": "/h"}


async def test_missing_executable_is_an_error(tmp_path: Path) -> None:
    out = await _target("kasauti-no-such-binary-xyz --flag", tmp_path).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "could not start" in out.error


async def test_empty_command_is_an_error(tmp_path: Path) -> None:
    out = await _target("   ", tmp_path).call(CASE, 0)
    assert out.error is not None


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
