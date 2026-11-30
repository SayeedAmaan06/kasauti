"""Python target: module:function, sync or async, with a timeout."""

from __future__ import annotations

import uuid
from pathlib import Path

from kasauti.models import Case, TargetSpec
from kasauti.targets.factory import make_target

CASE = Case(id="c1", input={"x": 4})

MODULE = """
import asyncio
import time

def double(inp):
    return {"y": inp["x"] * 2}

async def adouble(inp):
    await asyncio.sleep(0)
    return {"y": inp["x"] * 2, "_kasauti": {"cost_usd": 0.1}}

def slow(inp):
    time.sleep(3)
    return {}

async def aslow(inp):
    await asyncio.sleep(30)
    return {}

def boom(inp):
    raise RuntimeError("secret input " + str(inp))

def mutate(inp):
    inp["x"] = 99
    return inp

NOT_CALLABLE = 3
"""


def _module(tmp_path: Path) -> str:
    name = f"kasauti_test_mod_{uuid.uuid4().hex}"
    (tmp_path / f"{name}.py").write_text(MODULE, encoding="utf-8", newline="\n")
    return name


async def _call(tmp_path: Path, function: str, timeout_s: float = 5) -> object:
    target = make_target(
        TargetSpec(type="python", function=function, timeout_s=timeout_s), tmp_path
    )
    out = await target.call(CASE, 1)
    await target.aclose()
    return out


async def test_sync_function(tmp_path: Path) -> None:
    out = await _call(tmp_path, f"{_module(tmp_path)}:double")
    assert out.error is None  # type: ignore[attr-defined]
    assert out.output == {"y": 8}  # type: ignore[attr-defined]
    assert out.trial == 1  # type: ignore[attr-defined]


async def test_async_function_and_envelope(tmp_path: Path) -> None:
    out = await _call(tmp_path, f"{_module(tmp_path)}:adouble")
    assert out.output == {"y": 8}  # type: ignore[attr-defined]
    assert out.cost_usd == 0.1  # type: ignore[attr-defined]


async def test_sync_timeout(tmp_path: Path) -> None:
    out = await _call(tmp_path, f"{_module(tmp_path)}:slow", timeout_s=0.2)
    assert out.output is None  # type: ignore[attr-defined]
    assert "timed out" in out.error  # type: ignore[attr-defined]


async def test_async_timeout(tmp_path: Path) -> None:
    out = await _call(tmp_path, f"{_module(tmp_path)}:aslow", timeout_s=0.2)
    assert "timed out" in out.error  # type: ignore[attr-defined]


async def test_exception_becomes_secret_free_error(tmp_path: Path) -> None:
    out = await _call(tmp_path, f"{_module(tmp_path)}:boom")
    assert out.error is not None  # type: ignore[attr-defined]
    assert "RuntimeError" in out.error  # type: ignore[attr-defined]
    assert "secret input" not in out.error  # type: ignore[attr-defined]


async def test_function_cannot_mutate_case(tmp_path: Path) -> None:
    out = await _call(tmp_path, f"{_module(tmp_path)}:mutate")
    assert out.output == {"x": 99}  # type: ignore[attr-defined]
    assert CASE.input == {"x": 4}


async def test_bad_specs_are_errors(tmp_path: Path) -> None:
    name = _module(tmp_path)
    for function in [
        "no_colon",
        "kasauti_missing_mod_zz:f",
        f"{name}:absent",
        f"{name}:NOT_CALLABLE",
    ]:
        out = await _call(tmp_path, function)
        assert out.output is None  # type: ignore[attr-defined]
        assert out.error  # type: ignore[attr-defined]
