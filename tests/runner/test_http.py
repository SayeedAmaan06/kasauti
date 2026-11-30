"""HTTP target: JSON POST, header templating, retries, secret-free errors."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from kasauti.models import Case, TargetSpec
from kasauti.targets.http import HttpTarget

CASE = Case(id="c1", input={"q": "hello"})
URL = "https://target.invalid/run"
SECRET = "tok-very-secret-999"


async def _no_sleep(_: float) -> None:
    return None


def _make(
    handler: Callable[[httpx.Request], httpx.Response],
    **kw: object,
) -> HttpTarget:
    spec = TargetSpec(type="http", url=URL, **kw)  # type: ignore[arg-type]
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return HttpTarget(spec, client=client, sleep=_no_sleep)


async def test_posts_input_and_reads_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"a": 1, "_kasauti": {"cost_usd": 0.5}})

    target = _make(handler)
    out = await target.call(CASE, 2)
    assert out.error is None
    assert out.output == {"a": 1}
    assert out.cost_usd == 0.5
    assert out.trial == 2
    assert seen[0].method == "POST"
    assert json.loads(seen[0].content) == {"q": "hello"}
    await target.aclose()


async def test_header_templating_uses_only_allowed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASAUTI_TOKEN", SECRET)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    target = _make(
        handler, env=["KASAUTI_TOKEN"], headers={"Authorization": "Bearer ${KASAUTI_TOKEN}"}
    )
    out = await target.call(CASE, 0)
    assert out.error is None
    assert seen[0].headers["Authorization"] == f"Bearer {SECRET}"


async def test_header_referencing_disallowed_var_is_secret_free_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KASAUTI_TOKEN", SECRET)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, json={})

    target = _make(handler, headers={"X-Api-Key-Header": "${KASAUTI_TOKEN}"})
    out = await target.call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert SECRET not in out.error
    assert "X-Api-Key-Header" not in out.error
    assert calls == []


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_retries_on_429_and_5xx(status: int) -> None:
    statuses = [status, 200]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(statuses.pop(0), json={"ok": True})

    out = await _make(handler, retries=1).call(CASE, 0)
    assert out.error is None
    assert out.output == {"ok": True}


async def test_never_retries_other_4xx(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KASAUTI_TOKEN", SECRET)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, text=f"bad header {SECRET}")

    target = _make(handler, retries=3, env=["KASAUTI_TOKEN"], headers={"X-Key": "${KASAUTI_TOKEN}"})
    out = await target.call(CASE, 0)
    assert calls == [1]
    assert out.error is not None
    assert "400" in out.error
    assert SECRET not in out.error
    assert "X-Key" not in out.error


async def test_timeouts_retry_then_error() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=request)

    out = await _make(handler, retries=2).call(CASE, 0)
    assert len(calls) == 3
    assert out.error is not None
    assert "timed out" in out.error


async def test_connection_error_retries() -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(200, json=[1, 2])

    out = await _make(handler, retries=1).call(CASE, 0)
    assert out.error is None
    assert out.output == [1, 2]


async def test_non_json_body_is_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>oops</html>")

    out = await _make(handler).call(CASE, 0)
    assert out.output is None
    assert out.error is not None
    assert "not JSON" in out.error


async def test_backoff_is_capped() -> None:
    sleeps: list[float] = []

    async def record(delay: float) -> None:
        sleeps.append(delay)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    spec = TargetSpec(type="http", url=URL, retries=8)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = await HttpTarget(spec, client=client, sleep=record).call(CASE, 0)
    assert out.error is not None
    assert len(sleeps) == 8
    assert sleeps == sorted(sleeps)
    assert max(sleeps) <= 8.0


async def test_owned_client_is_closed() -> None:
    target = HttpTarget(TargetSpec(type="http", url=URL))
    await target.aclose()
