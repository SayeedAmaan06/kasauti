"""Model clients over httpx.MockTransport and a fake litellm module. No network."""

from __future__ import annotations

import json
import sys
import traceback
import types
from typing import Any

import httpx
import pytest

from kasauti.clients.errors import ModelClientError
from kasauti.clients.litellm_client import LiteLLMClient
from kasauti.clients.openai_compat import OpenAICompatClient
from kasauti.protocols import ModelClient

KEY = "sk-test-SECRET-1234567890"
SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}}


def _reply(content: str | None) -> dict[str, Any]:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def _client(handler: Any) -> OpenAICompatClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatClient("https://llm.example/v1/", KEY, http=http)


def _all_text(exc: BaseException) -> str:
    return str(exc) + repr(exc) + "".join(traceback.format_exception(exc))


async def test_complete_posts_chat_completion_and_returns_content() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_reply("hi"))

    client = _client(handler)
    text = await client.complete("gpt-4o", "sys", "usr")

    assert isinstance(client, ModelClient)
    assert text == "hi"
    request = seen[0]
    assert str(request.url) == "https://llm.example/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "gpt-4o"
    assert body["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "usr"},
    ]
    assert "response_format" not in body


async def test_json_schema_maps_to_structured_output() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=_reply('{"a": "x"}'))

    await _client(handler).complete("m", "s", "u", json_schema=SCHEMA)

    fmt = bodies[0]["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["schema"] == SCHEMA
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["name"]


async def test_empty_key_sends_no_authorization_header() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_reply("ok"))

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await OpenAICompatClient("http://localhost:11434/v1", "", http=http).complete("m", "s", "u")

    assert "authorization" not in seen[0].headers


def test_repr_hides_the_key() -> None:
    client = OpenAICompatClient("https://llm.example/v1", KEY)

    assert KEY not in repr(client)
    assert KEY not in str(client)
    assert "llm.example" in repr(client)


def _raise_connect(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"cannot reach, key {KEY}", request=request)


def _raise_timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout(f"slow {KEY}", request=request)


# Plan test: no API key in any exception text.
@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(401, json={"error": {"message": f"bad key {KEY}"}}),
        lambda r: httpx.Response(500, text=f"oops {KEY}"),
        lambda r: httpx.Response(200, text=f"not json {KEY}"),
        lambda r: httpx.Response(200, json={"unexpected": KEY}),
        lambda r: httpx.Response(200, json=_reply(None)),
        _raise_connect,
        _raise_timeout,
    ],
)
async def test_no_api_key_in_any_exception_text(handler: Any) -> None:
    with pytest.raises(ModelClientError) as info:
        await _client(handler).complete("m", "s", "u")

    assert KEY not in _all_text(info.value)
    assert info.value.__cause__ is None
    assert info.value.__context__ is None


def test_repr_strips_userinfo_from_the_base_url() -> None:
    client = OpenAICompatClient("https://user:hunter2@llm.example/v1", KEY)

    assert "hunter2" not in repr(client)
    assert "llm.example" in repr(client)


async def test_status_code_is_reported() -> None:
    with pytest.raises(ModelClientError, match="429"):
        await _client(lambda r: httpx.Response(429, text="slow down")).complete("m", "s", "u")


async def test_owned_http_client_is_closed_by_aclose() -> None:
    client = OpenAICompatClient("https://llm.example/v1", KEY, timeout_s=5)
    async with client:
        pass

    assert client.closed is True


async def test_borrowed_http_client_is_left_open() -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    client = OpenAICompatClient("https://llm.example/v1", KEY, http=http)
    await client.aclose()

    assert http.is_closed is False
    await http.aclose()


def test_bad_timeout_is_rejected() -> None:
    with pytest.raises(ValueError, match="timeout"):
        OpenAICompatClient("https://llm.example/v1", KEY, timeout_s=0)


# ---------------------------------------------------------------- litellm


async def test_litellm_missing_gives_an_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "litellm", None)

    with pytest.raises(ImportError, match=r"kasauti\[litellm\]"):
        await LiteLLMClient().complete("m", "s", "u")


def _fake_litellm(result: Any) -> types.ModuleType:
    module = types.ModuleType("litellm")
    module.calls = []  # type: ignore[attr-defined]

    async def acompletion(**kwargs: Any) -> Any:
        module.calls.append(kwargs)  # type: ignore[attr-defined]
        if isinstance(result, Exception):
            raise result
        return result

    module.acompletion = acompletion  # type: ignore[attr-defined]
    return module


async def test_litellm_adapter_calls_acompletion(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake_litellm(_reply("done"))
    fake.suppress_debug_info = False  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "litellm", fake)

    client = LiteLLMClient(api_key=KEY)
    text = await client.complete("anthropic/claude", "s", "u", json_schema=SCHEMA)

    assert text == "done"
    assert fake.suppress_debug_info is True  # type: ignore[attr-defined]
    call = fake.calls[0]  # type: ignore[attr-defined]
    assert call["model"] == "anthropic/claude"
    assert call["api_key"] == KEY
    assert call["response_format"]["json_schema"]["schema"] == SCHEMA
    assert KEY not in repr(client)


async def test_litellm_errors_hide_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "litellm", _fake_litellm(RuntimeError(f"auth {KEY}")))

    with pytest.raises(ModelClientError) as info:
        await LiteLLMClient(api_key=KEY).complete("m", "s", "u")

    assert KEY not in _all_text(info.value)
    assert info.value.__context__ is None


async def test_litellm_bad_shape_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "litellm", _fake_litellm({"choices": []}))

    with pytest.raises(ModelClientError, match="shape"):
        await LiteLLMClient().complete("m", "s", "u")
