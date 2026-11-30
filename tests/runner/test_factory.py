"""make_target dispatches on the spec type; open_target always closes what it opened."""

from __future__ import annotations

import asyncio
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

from kasauti.models import Case, TargetSpec
from kasauti.protocols import Target
from kasauti.targets.command import CommandTarget
from kasauti.targets.factory import make_target, open_target
from kasauti.targets.http import HttpTarget
from kasauti.targets.openai import OpenAITarget
from kasauti.targets.python import PythonTarget

CASE = Case(id="c1", input={"x": 1})


@pytest.mark.parametrize(
    ("spec", "kind"),
    [
        (TargetSpec(type="command", run="x"), CommandTarget),
        (TargetSpec(type="http", url="https://h.invalid"), HttpTarget),
        (TargetSpec(type="python", function="m:f"), PythonTarget),
        (TargetSpec(type="openai", model="m"), OpenAITarget),
    ],
)
async def test_make_target(spec: TargetSpec, kind: type, tmp_path: Path) -> None:
    target = make_target(spec, tmp_path)
    assert isinstance(target, kind)
    assert isinstance(target, Target)
    await target.aclose()


@pytest.mark.parametrize(
    "spec",
    [TargetSpec(type="http", url="https://h.invalid"), TargetSpec(type="openai", model="m")],
)
async def test_open_target_closes_the_http_client(spec: TargetSpec, tmp_path: Path) -> None:
    async with open_target(spec, tmp_path) as target:
        client = target._client  # type: ignore[attr-defined]
        assert not client.is_closed
    assert client.is_closed


async def test_open_target_closes_even_when_the_body_raises(tmp_path: Path) -> None:
    spec = TargetSpec(type="http", url="https://h.invalid")
    seen: list[httpx.AsyncClient] = []

    async def body() -> None:
        async with open_target(spec, tmp_path) as target:
            seen.append(target._client)  # type: ignore[attr-defined]
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await body()
    assert seen[0].is_closed


async def test_open_target_shuts_the_python_pool(tmp_path: Path) -> None:
    name = f"kasauti_fac_{uuid.uuid4().hex}"
    (tmp_path / f"{name}.py").write_text("def f(i):\n    return i\n", encoding="utf-8")
    spec = TargetSpec(type="python", function=f"{name}:f")
    async with open_target(spec, tmp_path) as target:
        assert (await target.call(CASE, 0)).output == {"x": 1}
    closed = await target.call(CASE, 0)
    assert closed.error == "python target is closed"


async def test_aclose_kills_running_children(tmp_path: Path) -> None:
    script = tmp_path / "sleep.py"
    script.write_text("import time\ntime.sleep(60)\n", encoding="utf-8", newline="\n")
    run = f'"{sys.executable}" sleep.py'.replace("\\", "/")
    spec = TargetSpec(type="command", run=run, timeout_s=50, retries=0)
    async with open_target(spec, tmp_path) as target:
        task = asyncio.create_task(target.call(CASE, 0))
        await asyncio.sleep(0.7)
        started = time.monotonic()
    out = await asyncio.wait_for(task, 10)
    assert time.monotonic() - started < 10
    assert out.output is None
    assert out.error is not None
    closed = await target.call(CASE, 0)
    assert closed.error == "command target is closed"
