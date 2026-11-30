"""Failure paths that must become CaseOutput.error, never an exception."""

from __future__ import annotations

import datetime
import sys
import uuid
from pathlib import Path

import httpx
import pytest

from kasauti.cache import Cache, cache_key
from kasauti.models import Case, CaseOutput, SuiteConfig, TargetSpec
from kasauti.runner import run_suite
from kasauti.targets.command import split_command
from kasauti.targets.factory import make_target
from kasauti.targets.http import HttpTarget

CASE = Case(id="c1", input={"x": 1})
DATE_CASE = Case(id="d1", input={"when": datetime.date(2026, 1, 1)})
SUITE = SuiteConfig(name="s", target=TargetSpec(type="command", run="x"), cases="c.jsonl")


def _py_module(tmp_path: Path, body: str) -> str:
    name = f"kasauti_nr_{uuid.uuid4().hex}"
    (tmp_path / f"{name}.py").write_text(body, encoding="utf-8", newline="\n")
    return name


async def _py_call(tmp_path: Path, function: str, case: Case = CASE) -> CaseOutput:
    target = make_target(TargetSpec(type="python", function=function), tmp_path)
    return await target.call(case, 0)


@pytest.mark.parametrize(
    "body",
    ["def f(:\n", "raise ValueError('secret')\n", "import sys\nsys.exit(4)\n"],
)
async def test_python_import_failures(tmp_path: Path, body: str) -> None:
    out = await _py_call(tmp_path, f"{_py_module(tmp_path, body)}:f")
    assert out.error is not None
    assert "secret" not in out.error


async def test_python_leading_dot_module(tmp_path: Path) -> None:
    out = await _py_call(tmp_path, ".rel:f")
    assert out.error is not None


async def test_python_sys_exit_and_unserialisable_output(tmp_path: Path) -> None:
    name = _py_module(
        tmp_path, "import sys\ndef bye(i):\n    sys.exit(1)\ndef obj(i):\n    return object()\n"
    )
    bye = await _py_call(tmp_path, f"{name}:bye")
    assert bye.error is not None
    assert bye.error.startswith("python target raised SystemExit")
    obj = await _py_call(tmp_path, f"{name}:obj")
    assert obj.error is not None
    assert "JSON" in obj.error


async def test_command_unserialisable_input_and_nested_stdout(tmp_path: Path) -> None:
    script = tmp_path / "deep.py"
    script.write_text("print('[' * 100000)\n", encoding="utf-8", newline="\n")
    spec = TargetSpec(type="command", run=f'"{sys.executable}" deep.py'.replace("\\", "/"))
    target = make_target(spec, tmp_path)
    bad_input = await target.call(DATE_CASE, 0)
    assert bad_input.error is not None
    assert "JSON" in bad_input.error
    deep = await target.call(CASE, 0)
    assert deep.error is not None
    assert "not JSON" in deep.error


async def test_command_unbalanced_quote(tmp_path: Path) -> None:
    out = await make_target(TargetSpec(type="command", run='python "oops'), tmp_path).call(CASE, 0)
    assert out.error is not None
    assert "parse" in out.error


def test_split_command_keeps_quoted_spaces() -> None:
    assert split_command('prog --a="b c" d') == ["prog", "--a=b c", "d"]


async def test_http_failures_are_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASAUTI_UNI", "café-☃")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    spec = TargetSpec(type="http", url="https://h.invalid", env=["KASAUTI_UNI"])
    header_spec = spec.model_copy(update={"headers": {"X": "${KASAUTI_UNI}"}})
    uni = await HttpTarget(header_spec, client=client).call(CASE, 0)
    assert uni.error is not None
    assert "caf" not in uni.error
    date = await HttpTarget(spec, client=client).call(DATE_CASE, 0)
    assert date.error is not None
    # Validation now refuses this URL, so build the spec unvalidated to prove call() still copes.
    bad_url = TargetSpec.model_construct(type="http", url="http://[::1")
    out = await HttpTarget(bad_url, client=client).call(CASE, 0)
    assert out.error is not None


def test_cache_unreadable_entry_is_a_miss(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    (cache.dir / f"{key}.json").mkdir(parents=True)
    assert cache.get(key) is None
    (cache.dir / f"{key}.json").rmdir()
    (cache.dir / f"{key}.json").write_bytes(b"\xff\xfe\x00bad")
    assert cache.get(key) is None


class _Echo:
    def __init__(self) -> None:
        self.calls = 0

    async def call(self, case: Case, trial: int) -> CaseOutput:
        self.calls += 1
        return CaseOutput(case_id=case.id, trial=trial, output=1)

    async def aclose(self) -> None:
        return None


async def test_runner_ignores_forged_cache_entry(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    cache.put(cache_key("fp", CASE, 0), CaseOutput(case_id="other", trial=0, output=99))
    target = _Echo()
    outs = await run_suite(
        SUITE, [CASE], target, trials=1, concurrency=1, cache=cache, replay=False, fingerprint="fp"
    )
    assert target.calls == 1
    assert outs[0].output == 1


async def test_runner_survives_cache_write_failure_and_bad_input(tmp_path: Path) -> None:
    class Broken(Cache):
        def put(self, key: str, out: CaseOutput) -> None:
            raise OSError("disk full")

    outs = await run_suite(
        SUITE,
        [CASE, DATE_CASE],
        _Echo(),
        trials=1,
        concurrency=2,
        cache=Broken(tmp_path),
        replay=False,
        fingerprint="fp",
    )
    assert [o.output for o in outs] == [1, 1]


async def test_cache_without_fingerprint_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="non-empty fingerprint"):
        await run_suite(
            SUITE, [CASE], _Echo(), trials=1, concurrency=1, cache=Cache(tmp_path), replay=False
        )


async def test_runner_handles_target_returning_none() -> None:
    class Bad(_Echo):
        async def call(self, case: Case, trial: int) -> CaseOutput:
            return None  # type: ignore[return-value]

    outs = await run_suite(SUITE, [CASE], Bad(), trials=1, concurrency=1, cache=None, replay=False)
    assert outs[0].error == "target returned no CaseOutput"
