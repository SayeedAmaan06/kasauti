"""Model clients over httpx.MockTransport and a fake litellm module. No network."""

from __future__ import annotations

import asyncio
import json
import random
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


class _Sleeps:
    """Records requested sleeps instead of waiting."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)


def _client(handler: Any, sleep: _Sleeps | None = None, **kwargs: Any) -> OpenAICompatClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatClient(
        "https://llm.example/v1/",
        KEY,
        http=http,
        sleep=sleep if sleep is not None else _Sleeps(),
        rng=random.Random(7),
        **kwargs,
    )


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


@pytest.mark.parametrize(
    "url",
    [
        "http://llm.example/v1",  # a key would travel in clear text
        "https://user:hunter2@llm.example/v1",
        "ftp://llm.example/v1",
        "http://169.254.169.254/v1",
        "https://metadata.google.internal/v1",
    ],
)
def test_unsafe_base_url_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="url") as info:
        OpenAICompatClient(url, KEY)

    assert "hunter2" not in str(info.value)
    assert KEY not in str(info.value)


@pytest.mark.parametrize("url", ["https://llm.example/v1?x=1", "https://llm.example/v1#frag"])
def test_base_url_with_query_or_fragment_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="query or fragment"):
        OpenAICompatClient(url, KEY)


@pytest.mark.parametrize("bad", ["sk-abc\r\nX-Evil: 1", "sk-\x00"])
def test_api_key_with_control_characters_is_refused_without_echo(bad: str) -> None:
    with pytest.raises(ValueError, match="control") as info:
        OpenAICompatClient("https://llm.example/v1", bad)
    assert bad not in str(info.value)


async def test_redirect_is_a_permanent_error_not_a_body() -> None:
    handler, calls = _sequence(
        httpx.Response(302, headers={"Location": "https://elsewhere.example/"}),
        httpx.Response(200, json=_reply("x")),
    )

    with pytest.raises(ModelClientError, match="302"):
        await _client(handler).complete("m", "s", "u")
    assert len(calls) == 1


async def test_requests_ask_for_an_uncompressed_body() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_reply("ok"))

    await _client(handler).complete("m", "s", "u")

    assert seen[0].headers["accept-encoding"] == "identity"


def test_owned_http_client_ignores_proxy_and_netrc_environment() -> None:
    client = OpenAICompatClient("http://localhost:8000/v1", KEY)

    assert client._http.trust_env is False


@pytest.mark.parametrize("url", ["http://localhost:11434/v1", "http://127.0.0.1:8000/v1"])
def test_http_on_loopback_is_allowed(url: str) -> None:
    assert "OpenAICompatClient" in repr(OpenAICompatClient(url, KEY))


# ---------------------------------------------------------------- retries


def _sequence(*responses: Any) -> tuple[Any, list[int]]:
    """A handler that plays ``responses`` in order (callables are called)."""
    queue = list(responses)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        item = queue.pop(0)
        return item(request) if callable(item) else item

    return handler, calls


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_transient_status_is_retried_then_succeeds(status: int) -> None:
    handler, calls = _sequence(httpx.Response(status), httpx.Response(200, json=_reply("ok")))
    sleeps = _Sleeps()

    assert await _client(handler, sleeps).complete("m", "s", "u") == "ok"
    assert len(calls) == 2
    assert len(sleeps.delays) == 1


@pytest.mark.parametrize("failure", [_raise_connect, _raise_timeout])
async def test_connection_errors_and_timeouts_are_retried(failure: Any) -> None:
    handler, calls = _sequence(failure, httpx.Response(200, json=_reply("ok")))

    assert await _client(handler).complete("m", "s", "u") == "ok"
    assert len(calls) == 2


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_other_4xx_is_never_retried(status: int) -> None:
    handler, calls = _sequence(httpx.Response(status), httpx.Response(200, json=_reply("x")))
    sleeps = _Sleeps()

    with pytest.raises(ModelClientError, match=str(status)):
        await _client(handler, sleeps).complete("m", "s", "u")
    assert len(calls) == 1
    assert sleeps.delays == []


async def test_gives_up_after_three_attempts_by_default() -> None:
    handler, calls = _sequence(*[httpx.Response(503, text=f"down {KEY}")] * 5)
    sleeps = _Sleeps()

    with pytest.raises(ModelClientError, match="503") as info:
        await _client(handler, sleeps).complete("m", "s", "u")

    assert len(calls) == 3
    assert len(sleeps.delays) == 2
    assert "3 attempts" in str(info.value)
    assert KEY not in _all_text(info.value)
    assert info.value.__context__ is None


async def test_max_attempts_is_configurable() -> None:
    handler, calls = _sequence(*[httpx.Response(500)] * 5)

    with pytest.raises(ModelClientError):
        await _client(handler, max_attempts=1).complete("m", "s", "u")
    assert len(calls) == 1


def test_backoff_is_capped_and_jittered_from_the_seeded_rng() -> None:
    def run() -> list[float]:
        handler, _ = _sequence(*[httpx.Response(500)] * 8)
        sleeps = _Sleeps()
        with pytest.raises(ModelClientError):
            asyncio.run(_client(handler, sleeps, max_attempts=8).complete("m", "s", "u"))
        return sleeps.delays

    first, second = run(), run()

    assert first == second  # same seed, same delays
    assert len(set(first)) > 1  # jittered, not constant
    assert all(0.0 <= d <= 8.0 for d in first)  # capped


async def test_retry_after_is_honoured_up_to_a_cap() -> None:
    handler, _ = _sequence(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(429, headers={"Retry-After": "100000"}),
        httpx.Response(200, json=_reply("ok")),
    )
    sleeps = _Sleeps()

    assert await _client(handler, sleeps).complete("m", "s", "u") == "ok"
    assert sleeps.delays[0] >= 7.0
    assert sleeps.delays[1] == pytest.approx(30.0)


async def test_unparseable_retry_after_falls_back_to_backoff() -> None:
    handler, _ = _sequence(
        httpx.Response(503, headers={"Retry-After": "soon"}),
        httpx.Response(200, json=_reply("ok")),
    )
    sleeps = _Sleeps()

    assert await _client(handler, sleeps).complete("m", "s", "u") == "ok"
    assert 0.0 <= sleeps.delays[0] <= 8.0


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_attempts": 0}, "max_attempts"),
        ({"total_timeout_s": 0}, "total_timeout_s"),
        ({"max_body_bytes": 0}, "max_body_bytes"),
    ],
)
def test_bad_limits_are_rejected(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        OpenAICompatClient("https://llm.example/v1", KEY, **kwargs)


# ---------------------------------------------------------------- bounds


async def test_oversized_body_is_refused_at_the_read() -> None:
    big = json.dumps(_reply("x" * 5000)).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        # A streamed body with no Content-Length: only a counter can stop it.
        return httpx.Response(200, stream=httpx.ByteStream(big), headers={})

    handler_calls, calls = _sequence(handler, handler, handler)
    with pytest.raises(ModelClientError, match="too large") as info:
        await _client(handler_calls, max_body_bytes=1000).complete("m", "s", "u")
    assert len(calls) == 1  # not retried
    assert info.value.__context__ is None


async def test_body_under_the_cap_is_read() -> None:
    handler, _ = _sequence(httpx.Response(200, json=_reply("small")))

    assert await _client(handler, max_body_bytes=1000).complete("m", "s", "u") == "small"


class _SlowStream(httpx.AsyncByteStream):
    """Trickles bytes forever: each chunk beats the read timeout, the total never ends."""

    async def __aiter__(self):  # type: ignore[no-untyped-def]
        while True:
            await asyncio.sleep(0.01)
            yield b" "


async def test_total_timeout_bounds_a_trickling_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_SlowStream())

    with pytest.raises(ModelClientError, match="timed out") as info:
        await _client(handler, total_timeout_s=0.05, max_attempts=2).complete("m", "s", "u")
    assert info.value.__context__ is None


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
