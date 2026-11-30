"""Python target: module:function, sync or async, with a timeout."""

from __future__ import annotations

import asyncio
import contextlib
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


THREADS = """
import threading

def where(inp):
    return {"thread": threading.current_thread().name}
"""


async def test_sync_function_runs_on_the_targets_own_pool(tmp_path: Path) -> None:
    name = f"kasauti_thr_{uuid.uuid4().hex}"
    (tmp_path / f"{name}.py").write_text(THREADS, encoding="utf-8", newline="\n")
    target = make_target(TargetSpec(type="python", function=f"{name}:where"), tmp_path)
    out = await target.call(CASE, 0)
    assert out.output["thread"].startswith("kasauti-python-target")
    await target.aclose()
    after = await target.call(CASE, 0)
    assert after.output is None
    assert after.error == "python target is closed"


async def test_two_roots_with_the_same_module_name_run_their_own_code(tmp_path: Path) -> None:
    name = f"kasauti_same_{uuid.uuid4().hex}"
    targets = []
    for side in ("base", "head"):
        root = tmp_path / side
        root.mkdir()
        body = f"def answer(inp):\n    return {{'side': {side!r}}}\n"
        (root / f"{name}.py").write_text(body, encoding="utf-8", newline="\n")
        targets.append(make_target(TargetSpec(type="python", function=f"{name}:answer"), root))
    base, head = targets
    assert (await base.call(CASE, 0)).output == {"side": "base"}
    assert (await head.call(CASE, 0)).output == {"side": "head"}
    assert (await base.call(CASE, 0)).output == {"side": "base"}
    for target in targets:
        await target.aclose()


async def test_sibling_helper_modules_are_reloaded_per_root(tmp_path: Path) -> None:
    tag = uuid.uuid4().hex
    entry, helper = f"kasauti_entry_{tag}", f"kasauti_helper_{tag}"
    targets = []
    for side in ("base", "head"):
        root = tmp_path / side
        root.mkdir()
        (root / f"{helper}.py").write_text(f"SIDE = {side!r}\n", encoding="utf-8")
        body = f"import {helper}\n\ndef answer(inp):\n    return {{'side': {helper}.SIDE}}\n"
        (root / f"{entry}.py").write_text(body, encoding="utf-8")
        targets.append(make_target(TargetSpec(type="python", function=f"{entry}:answer"), root))
    assert (await targets[0].call(CASE, 0)).output == {"side": "base"}
    assert (await targets[1].call(CASE, 0)).output == {"side": "head"}
    for target in targets:
        await target.aclose()


async def test_aclose_while_a_job_is_queued_never_raises(tmp_path: Path) -> None:
    name = _module(tmp_path)
    spec = TargetSpec(type="python", function=f"{name}:slow", concurrency=1, retries=0)
    target = make_target(spec, tmp_path)
    running = asyncio.create_task(target.call(CASE, 0))
    queued = asyncio.create_task(target.call(CASE, 1))
    await asyncio.sleep(0.2)
    await target.aclose()
    out = await asyncio.wait_for(queued, 5)
    assert out.error == "python target is closed"
    running.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await running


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
