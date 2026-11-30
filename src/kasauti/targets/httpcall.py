"""POST JSON with retries, shared by the ``http`` and ``openai`` targets.

Retries on timeout, connection error, 429 and 5xx with capped exponential
backoff; never on other 4xx. The response body is streamed and refused once it
passes ``MAX_RESPONSE_BYTES``. Failures are short strings that never quote a
URL, header, request body or response body.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from kasauti.targets.retry import BACKOFF_CAP_S, Attempt, Sleep, backoff_delay, with_retries

log = logging.getLogger("kasauti.targets.httpcall")

__all__ = ["BACKOFF_CAP_S", "MAX_RESPONSE_BYTES", "PostResult", "Sleep", "backoff_delay"]

# Largest response body read from an ``http`` or ``openai`` target, counted after
# decompression. A larger body is an error naming this cap.
MAX_RESPONSE_BYTES = 10 * 1024 * 1024
_TOO_MANY_REQUESTS = 429
_SERVER_ERROR = 500


@dataclass(frozen=True)
class PostResult:
    """Either a parsed JSON body or an error message."""

    body: Any = None
    error: str | None = None


class _BodyTooLarge(Exception):
    """The response body passed ``MAX_RESPONSE_BYTES``."""


def _retryable(status: int) -> bool:
    return status == _TOO_MANY_REQUESTS or status >= _SERVER_ERROR


async def _read_capped(response: httpx.Response) -> bytes:
    """The body, refused as soon as it passes ``MAX_RESPONSE_BYTES``."""
    limit = MAX_RESPONSE_BYTES
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise _BodyTooLarge
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > limit:
            raise _BodyTooLarge
        chunks.append(chunk)
    return b"".join(chunks)


def _parse(body: bytes) -> Attempt[Any]:
    try:
        return Attempt(value=json.loads(body))
    except (ValueError, RecursionError):
        # Never quote the body: gateway error pages can echo request headers.
        return Attempt(error=f"response is not JSON ({len(body)} bytes)")


async def _request(
    client: httpx.AsyncClient, url: str, payload: Any, headers: dict[str, str], timeout_s: float
) -> Attempt[Any]:
    # httpx's timeout is per phase; asyncio.timeout bounds the whole request and body.
    async with (
        asyncio.timeout(timeout_s),
        client.stream("POST", url, json=payload, headers=headers, timeout=timeout_s) as response,
    ):
        status = response.status_code
        if status >= 400:
            return Attempt(error=f"http status {status}", retryable=_retryable(status))
        body = await _read_capped(response)
    return _parse(body)


async def _attempt(
    client: httpx.AsyncClient, url: str, payload: Any, headers: dict[str, str], timeout_s: float
) -> Attempt[Any]:
    """One request, with every failure turned into a short, secret-free error."""
    try:
        return await _request(client, url, payload, headers, timeout_s)
    except (httpx.TimeoutException, TimeoutError):
        return Attempt(error=f"http request timed out after {timeout_s:g}s", retryable=True)
    except _BodyTooLarge:
        message = f"response body exceeded MAX_RESPONSE_BYTES ({MAX_RESPONSE_BYTES} bytes)"
        return Attempt(error=message)
    except httpx.TransportError as exc:
        return Attempt(error=f"http connection error: {type(exc).__name__}", retryable=True)
    except (httpx.HTTPError, httpx.InvalidURL, TypeError, ValueError) as exc:
        # Bad URL, undecodable body, non-ASCII header, non-JSON payload: not retryable.
        return Attempt(error=f"http request failed: {type(exc).__name__}")


async def post_json(
    client: httpx.AsyncClient,
    url: str,
    payload: Any,
    *,
    headers: dict[str, str],
    timeout_s: float,
    retries: int,
    sleep: Sleep = asyncio.sleep,
) -> PostResult:
    async def once() -> Attempt[Any]:
        return await _attempt(client, url, payload, headers, timeout_s)

    result = await with_retries(once, retries, sleep)
    if result.error is not None:
        return PostResult(error=result.error)
    return PostResult(body=result.value)
