"""Size caps: enforced at the read, reported by naming the cap, never quoting the content."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import httpx
import pytest

from kasauti import cache as cache_module
from kasauti.cache import Cache, cache_key
from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets import command, envelope, httpcall
from kasauti.targets.command import CommandTarget
from kasauti.targets.envelope import EnvelopeError, split_envelope
from kasauti.targets.http import HttpTarget
from kasauti.targets.openai import OpenAITarget

CASE = Case(id="c1", input={"q": 1})


async def _no_sleep(_: float) -> None:
    return None


def test_caps_are_documented_positive_constants() -> None:
    for value in (
        command.MAX_STDOUT_BYTES,
        httpcall.MAX_RESPONSE_BYTES,
        envelope.MAX_TRACE_EVENTS,
        envelope.MAX_TRACE_EVENT_BYTES,
        cache_module.MAX_CACHE_FILE_BYTES,
    ):
        assert isinstance(value, int)
        assert value > 0


async def test_command_stdout_cap_kills_the_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command, "MAX_STDOUT_BYTES", 1000)
    script = tmp_path / "flood.py"
    script.write_text(
        "import sys, time\nsys.stdout.write('Z' * 50000)\nsys.stdout.flush()\ntime.sleep(30)\n",
        encoding="utf-8",
        newline="\n",
    )
    run = f'"{sys.executable}" flood.py'.replace("\\", "/")
    target = CommandTarget(TargetSpec(type="command", run=run, timeout_s=25), tmp_path)
    started = time.monotonic()
    out = await target.call(CASE, 0)
    assert time.monotonic() - started < 15
    assert out.output is None
    assert out.error is not None
    assert "MAX_STDOUT_BYTES" in out.error
    assert "ZZZ" not in out.error


def _http(handler: httpx.MockTransport) -> HttpTarget:
    spec = TargetSpec(type="http", url="https://h.invalid/run")
    return HttpTarget(spec, client=httpx.AsyncClient(transport=handler), sleep=_no_sleep)


async def test_http_body_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpcall, "MAX_RESPONSE_BYTES", 100)
    body = {"text": "Y" * 500}
    out = await _http(httpx.MockTransport(lambda r: httpx.Response(200, json=body))).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "MAX_RESPONSE_BYTES" in out.error
    assert "YYY" not in out.error


async def test_http_body_cap_counts_streamed_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpcall, "MAX_RESPONSE_BYTES", 100)

    async def chunks():  # type: ignore[no-untyped-def]
        for _ in range(50):
            yield b"[" * 10

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=chunks())

    out = await _http(httpx.MockTransport(handler)).call(CASE, 0)
    assert out.error is not None
    assert "MAX_RESPONSE_BYTES" in out.error


async def test_http_declared_length_over_cap_is_refused_unread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(httpcall, "MAX_RESPONSE_BYTES", 100)
    read: list[int] = []

    async def chunks():  # type: ignore[no-untyped-def]
        read.append(1)
        yield b"{}"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": "5000"}, content=chunks())

    out = await _http(httpx.MockTransport(handler)).call(CASE, 0)
    assert out.error is not None
    assert "MAX_RESPONSE_BYTES" in out.error
    assert read == []


async def test_http_body_under_cap_is_fine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpcall, "MAX_RESPONSE_BYTES", 100)
    out = await _http(httpx.MockTransport(lambda r: httpx.Response(200, json={"a": 1}))).call(
        CASE, 0
    )
    assert out.output == {"a": 1}


async def test_openai_body_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(httpcall, "MAX_RESPONSE_BYTES", 100)
    reply = {"choices": [{"message": {"content": "W" * 500}}]}
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply))
    )
    target = OpenAITarget(TargetSpec(type="openai", model="m"), client=client, sleep=_no_sleep)
    out = await target.call(Case(id="c", input={"prompt": "x"}), 0)
    assert out.error is not None
    assert "MAX_RESPONSE_BYTES" in out.error
    assert "WWW" not in out.error


def test_trace_event_count_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(envelope, "MAX_TRACE_EVENTS", 2)
    events = [{"kind": "tool_call", "name": f"t{i}"} for i in range(3)]
    with pytest.raises(EnvelopeError, match="MAX_TRACE_EVENTS"):
        split_envelope({"_kasauti": {"trace": events}})
    _, trace, _ = split_envelope({"_kasauti": {"trace": events[:2]}})
    assert len(trace) == 2


def test_trace_event_size_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(envelope, "MAX_TRACE_EVENT_BYTES", 200)
    big = {"kind": "llm_call", "name": "m", "text": "S" * 500}
    with pytest.raises(EnvelopeError, match="MAX_TRACE_EVENT_BYTES") as info:
        split_envelope({"_kasauti": {"trace": [big]}})
    assert "SSS" not in str(info.value)


def test_cache_file_size_checked_before_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cache = Cache(tmp_path)
    key = cache_key("fp", CASE, 0)
    cache.put(key, CaseOutput(case_id="c1", trial=0, output="X" * 500))
    monkeypatch.setattr(cache_module, "MAX_CACHE_FILE_BYTES", 100)

    def refuse(*args: object, **kwargs: object) -> str:
        raise AssertionError("an oversized cache file must not be read")

    monkeypatch.setattr(Path, "read_text", refuse)
    monkeypatch.setattr(Path, "read_bytes", refuse)
    caplog.set_level("WARNING")
    assert cache.get(key) is None
    assert "MAX_CACHE_FILE_BYTES" in caplog.text
