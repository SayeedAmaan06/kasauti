"""Command and python targets honour TargetSpec.retries with the HTTP path's capped backoff."""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

from kasauti.models import Case, TargetSpec
from kasauti.targets.command import CommandTarget
from kasauti.targets.python import PythonTarget
from kasauti.targets.retry import backoff_delay

CASE = Case(id="c1", input={"x": 1})
# A timeout is this many times what one good attempt took just now.
ATTEMPT_SLACK = 10

FLAKY = """
import json, sys, time
from pathlib import Path
counter = Path(sys.argv[1])
n = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(n + 1))
mode, failures = sys.argv[2], int(sys.argv[3])
sys.stdin.read()
if n < failures:
    if mode == "exit":
        sys.exit(5)
    if mode == "hang":
        time.sleep(600)  # killed by the timeout long before
    if mode == "text":
        print("not json")
        sys.exit(0)
print(json.dumps({"attempt": n}))
"""


class Sleeps:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def _flaky(
    tmp_path: Path,
    mode: str,
    failures: int,
    *,
    retries: int,
    timeout_s: float = 60,
    sleeps: Sleeps | None = None,
) -> tuple[CommandTarget, Path]:
    script = tmp_path / "flaky.py"
    script.write_text(FLAKY, encoding="utf-8", newline="\n")
    counter = tmp_path / "count.txt"
    run = f'"{sys.executable}" flaky.py count.txt {mode} {failures}'.replace("\\", "/")
    spec = TargetSpec(type="command", run=run, retries=retries, timeout_s=timeout_s)
    return CommandTarget(spec, tmp_path, sleep=sleeps or Sleeps()), counter


async def test_command_retries_non_zero_exit_with_capped_backoff(tmp_path: Path) -> None:
    sleeps = Sleeps()
    target, counter = _flaky(tmp_path, "exit", 2, retries=2, sleeps=sleeps)
    out = await target.call(CASE, 0)
    assert out.error is None
    assert out.output == {"attempt": 2}
    assert counter.read_text() == "3"
    assert sleeps.delays == [backoff_delay(0), backoff_delay(1)]


async def test_command_gives_up_after_retries(tmp_path: Path) -> None:
    target, counter = _flaky(tmp_path, "exit", 9, retries=2)
    out = await target.call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "code 5" in out.error
    assert "after 3 attempts" in out.error
    assert counter.read_text() == "3"


async def _attempt_seconds(tmp_path: Path) -> float:
    """Wall time of one successful attempt of the flaky script, on this machine now."""
    probe = tmp_path / "probe"
    probe.mkdir()
    target, _ = _flaky(probe, "exit", 0, retries=0)
    started = time.perf_counter()
    out = await target.call(CASE, 0)
    assert out.error is None
    return time.perf_counter() - started


async def test_command_retries_a_timeout(tmp_path: Path) -> None:
    # The one timeout covers the hung attempt and the good one, so it scales with how
    # long a good attempt takes on this machine right now (a loaded CI runner included).
    timeout = max(4.0, ATTEMPT_SLACK * await _attempt_seconds(tmp_path))
    target, counter = _flaky(tmp_path, "hang", 1, retries=1, timeout_s=timeout)
    out = await target.call(CASE, 0)
    assert out.error is None
    assert out.output == {"attempt": 1}
    assert counter.read_text() == "2"


async def test_command_never_retries_successful_non_json(tmp_path: Path) -> None:
    target, counter = _flaky(tmp_path, "text", 5, retries=3)
    out = await target.call(CASE, 0)
    assert out.error is not None
    assert "not JSON" in out.error
    assert counter.read_text() == "1"


async def test_command_zero_retries_means_one_attempt(tmp_path: Path) -> None:
    target, counter = _flaky(tmp_path, "exit", 1, retries=0)
    out = await target.call(CASE, 0)
    assert out.error == "command exited with code 5"
    assert counter.read_text() == "1"


PY_MODULE = """
import asyncio

calls = {"flaky": 0, "hang": 0, "obj": 0}

def flaky(inp):
    calls["flaky"] += 1
    if calls["flaky"] < 3:
        raise RuntimeError("secret " + str(inp))
    return {"n": calls["flaky"]}

async def hang_once(inp):
    calls["hang"] += 1
    if calls["hang"] == 1:
        await asyncio.sleep(30)
    return {"n": calls["hang"]}

def obj(inp):
    calls["obj"] += 1
    return {"n": calls["obj"], "bad": object()}

def count(inp):
    return dict(calls)
"""


def _py(tmp_path: Path, function: str, **kw: object) -> tuple[PythonTarget, str, Sleeps]:
    name = f"kasauti_retry_{uuid.uuid4().hex}"
    (tmp_path / f"{name}.py").write_text(PY_MODULE, encoding="utf-8", newline="\n")
    spec = TargetSpec(type="python", function=f"{name}:{function}", **kw)  # type: ignore[arg-type]
    sleeps = Sleeps()
    return PythonTarget(spec, tmp_path, sleep=sleeps), name, sleeps


async def test_python_retries_raised_exception(tmp_path: Path) -> None:
    target, _, sleeps = _py(tmp_path, "flaky", retries=2)
    out = await target.call(CASE, 0)
    assert out.error is None
    assert out.output == {"n": 3}
    assert sleeps.delays == [backoff_delay(0), backoff_delay(1)]
    await target.aclose()


async def test_python_exhausted_retries_name_type_only(tmp_path: Path) -> None:
    target, _, _ = _py(tmp_path, "flaky", retries=1)
    out = await target.call(CASE, 0)
    assert out.error == "python target raised RuntimeError after 2 attempts"
    await target.aclose()


async def test_python_retries_timeout(tmp_path: Path) -> None:
    target, _, _ = _py(tmp_path, "hang_once", retries=1, timeout_s=0.3)
    out = await target.call(CASE, 0)
    assert out.error is None
    assert out.output == {"n": 2}
    await target.aclose()


async def test_python_does_not_retry_unserialisable_output(tmp_path: Path) -> None:
    target, name, _ = _py(tmp_path, "obj", retries=3)
    out = await target.call(CASE, 0)
    assert out.error is not None
    assert "JSON" in out.error
    module = sys.modules[name]
    assert module.calls["obj"] == 1
    await target.aclose()
