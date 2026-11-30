"""POST JSON with retries, shared by the ``http`` and ``openai`` targets.

Retries on timeout, connection error, 429 and 5xx with capped exponential
backoff; never on other 4xx. Failures are short strings that never quote a
URL, header, request body or response body.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger("kasauti.targets.httpcall")

Sleep = Callable[[float], Awaitable[None]]
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 8.0
_MAX_EXPONENT = 10
_TOO_MANY_REQUESTS = 429
_SERVER_ERROR = 500


@dataclass(frozen=True)
class PostResult:
    """Either a parsed JSON body or an error message."""

    body: Any = None
    error: str | None = None


def backoff_delay(attempt: int) -> float:
    """Delay before retry number ``attempt`` (0-based), capped at ``BACKOFF_CAP_S``."""
    return float(min(BACKOFF_BASE_S * (2 ** min(attempt, _MAX_EXPONENT)), BACKOFF_CAP_S))


def _retryable(status: int) -> bool:
    return status == _TOO_MANY_REQUESTS or status >= _SERVER_ERROR


async def _attempt(
    client: httpx.AsyncClient, url: str, payload: Any, headers: dict[str, str], timeout_s: float
) -> tuple[PostResult, bool]:
    """One request. Returns the result and whether it may be retried."""
    try:
        # httpx's timeout is per phase; asyncio.timeout bounds the whole request.
        async with asyncio.timeout(timeout_s):
            response = await client.post(url, json=payload, headers=headers, timeout=timeout_s)
    except (httpx.TimeoutException, TimeoutError):
        return PostResult(error=f"http request timed out after {timeout_s:g}s"), True
    except httpx.TransportError as exc:
        return PostResult(error=f"http connection error: {type(exc).__name__}"), True
    except (httpx.HTTPError, httpx.InvalidURL, TypeError, ValueError) as exc:
        # Bad URL, undecodable body, non-ASCII header, non-JSON payload: not retryable.
        return PostResult(error=f"http request failed: {type(exc).__name__}"), False
    if response.status_code >= 400:
        status = response.status_code
        return PostResult(error=f"http status {status}"), _retryable(status)
    try:
        return PostResult(body=response.json()), False
    except (ValueError, RecursionError):
        # Never quote the body: gateway error pages can echo request headers.
        size = len(response.content)
        return PostResult(error=f"response is not JSON ({size} bytes)"), False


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
    attempts = retries + 1
    result = PostResult(error="no attempt made")
    for attempt in range(attempts):
        result, retryable = await _attempt(client, url, payload, headers, timeout_s)
        if result.error is None or not retryable:
            return result
        if attempt < attempts - 1:
            log.info("retrying after %s (attempt %d of %d)", result.error, attempt + 1, attempts)
            await sleep(backoff_delay(attempt))
    if attempts > 1:
        return PostResult(error=f"{result.error} after {attempts} attempts")
    return result
