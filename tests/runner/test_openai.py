"""OpenAI target: a bare chat-completions call over httpx."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from kasauti.models import Case, TargetSpec
from kasauti.targets.openai import OpenAITarget

KEY = "sk-openai-test-key-abc"


async def _no_sleep(_: float) -> None:
    return None


def _reply(text: str) -> dict[str, Any]:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2},
    }


def _make(handler: Callable[[httpx.Request], httpx.Response], **kw: Any) -> OpenAITarget:
    if "api_key_env" in kw:
        kw.setdefault("env", [kw["api_key_env"]])
    spec = TargetSpec(type="openai", model="m1", url="https://llm.invalid/v1", **kw)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAITarget(spec, client=client, sleep=_no_sleep)


async def test_prompt_with_system_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASAUTI_OPENAI_KEY", KEY)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_reply("hi"))

    target = _make(handler, system="be brief", api_key_env="KASAUTI_OPENAI_KEY")
    out = await target.call(Case(id="c", input={"prompt": "hello"}), 0)
    assert out.error is None
    assert out.output == {"text": "hi"}
    assert len(out.trace) == 1
    assert out.trace[0].kind == "llm_call"
    assert out.trace[0].attrs["input_tokens"] == 3
    request = seen[0]
    assert str(request.url) == "https://llm.invalid/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "m1"
    assert body["messages"] == [
        {"role": "system", "content": "be brief"},
        {"role": "user", "content": "hello"},
    ]
    await target.aclose()


async def test_messages_input_without_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_reply("ok"))

    messages = [{"role": "user", "content": "x"}]
    out = await _make(handler).call(Case(id="c", input={"messages": messages}), 0)
    assert out.output == {"text": "ok"}
    assert "Authorization" not in seen[0].headers


async def test_llm_call_event_records_request_and_reply() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_reply("the reply"))

    target = _make(handler, system="sys")
    out = await target.call(Case(id="c", input={"prompt": "the question"}), 0)
    event = out.trace[0]
    assert event.args["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "the question"},
    ]
    assert event.args["model"] == "m1"
    assert event.text == "the reply"


async def test_attrs_drop_missing_usage_and_read_reply_model() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"model": "m1-2026", "choices": [{"message": {"content": "x"}}]}
        return httpx.Response(200, json=body)

    out = await _make(handler).call(Case(id="c", input={"prompt": "q"}), 0)
    attrs = out.trace[0].attrs
    assert None not in attrs.values()
    assert "input_tokens" not in attrs
    assert "output_tokens" not in attrs
    assert attrs["model"] == "m1-2026"


async def test_partial_usage_keeps_only_present_counts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = {"choices": [{"message": {"content": "x"}}], "usage": {"prompt_tokens": 7}}
        return httpx.Response(200, json=body)

    out = await _make(handler).call(Case(id="c", input={"prompt": "q"}), 0)
    attrs = out.trace[0].attrs
    assert attrs["input_tokens"] == 7
    assert "output_tokens" not in attrs
    assert None not in attrs.values()


async def test_key_is_never_taken_from_an_unnamed_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_reply("ok"))

    await _make(handler).call(Case(id="c", input={"prompt": "x"}), 0)
    assert "Authorization" not in seen[0].headers
    assert KEY not in str(seen[0].headers)


async def test_missing_key_env_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KASAUTI_OPENAI_KEY", raising=False)
    target = _make(lambda r: httpx.Response(200), api_key_env="KASAUTI_OPENAI_KEY")
    out = await target.call(Case(id="c", input={"prompt": "x"}), 0)
    assert out.error is not None
    assert "not set" in out.error


async def test_input_without_prompt_or_messages_is_error() -> None:
    out = await _make(lambda r: httpx.Response(200)).call(Case(id="c", input={"q": 1}), 0)
    assert out.error is not None


async def test_malformed_reply_is_error() -> None:
    out = await _make(lambda r: httpx.Response(200, json={"choices": []})).call(
        Case(id="c", input={"prompt": "x"}), 0
    )
    assert out.output is None
    assert out.error is not None


async def test_server_error_does_not_leak_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASAUTI_OPENAI_KEY", KEY)
    target = _make(
        lambda r: httpx.Response(401, text=f"bad key {KEY}"), api_key_env="KASAUTI_OPENAI_KEY"
    )
    out = await target.call(Case(id="c", input={"prompt": "x"}), 0)
    assert out.error is not None
    assert KEY not in out.error
