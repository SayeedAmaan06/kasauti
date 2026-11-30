"""A ``ModelClient`` over any OpenAI-compatible chat completions endpoint.

The API key is held privately, sent only in the ``Authorization`` header, and never
appears in an exception, ``repr`` or log line. Errors are raised as
``ModelClientError`` with the original exception dropped (``from None``), because
httpx exception text can echo request details.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit

import httpx

from kasauti.clients.errors import ModelClientError
from kasauti.models import check_target_url

logger = logging.getLogger("kasauti.clients.openai_compat")

SCHEMA_NAME = "kasauti_response"
MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_RETRY_AFTER_S = 30.0
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 8.0
HTTP_REDIRECT = 300
MIN_PRINTABLE = 0x20
DEL = 0x7F
HTTP_TOO_MANY_REQUESTS = 429
HTTP_SERVER_ERROR = 500


def chat_body(
    model: str, system: str, user: str, json_schema: dict[str, Any] | None
) -> dict[str, Any]:
    """The request body shared by the OpenAI-compatible and litellm clients."""
    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if json_schema is not None:
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": SCHEMA_NAME, "schema": json_schema, "strict": True},
        }
    return body


def message_content(payload: Any) -> str:
    """Read ``choices[0].message.content`` from a decoded response, or raise.

    Every ``ModelClientError`` in this package is raised outside the ``except`` block
    that caught the cause, so neither ``__cause__`` nor ``__context__`` links back to an
    exception that could carry request headers or response text.
    """
    content: Any = None
    shape_ok = True
    try:
        content = payload["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        shape_ok = False
    if not shape_ok:
        raise ModelClientError("unexpected response shape from the model API")
    if not isinstance(content, str):
        raise ModelClientError("the model API returned no text content")
    return content


@dataclass(frozen=True)
class _Transient:
    """A failure worth retrying. ``reason`` is safe text; ``retry_after`` is seconds."""

    reason: str
    retry_after: float | None = None


def _retry_after(value: str | None) -> float | None:
    """``Retry-After`` in seconds, or None. HTTP-date values fall back to backoff."""
    if value is None:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _is_transient(status: int) -> bool:
    return status == HTTP_TOO_MANY_REQUESTS or status >= HTTP_SERVER_ERROR


async def _read_capped(response: httpx.Response, limit: int) -> bytes:
    """Read the body, refusing it once it passes ``limit`` bytes."""
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise ModelClientError(f"model API response too large (over {limit} bytes)")
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > limit:
            raise ModelClientError(f"model API response too large (over {limit} bytes)")
        chunks.append(chunk)
    return b"".join(chunks)


def base_url_problems(base_url: str) -> list[str]:
    """Why ``base_url`` would be refused, as value-free text; empty when it is fine.

    Network-free and key-free, so a run can report a bad endpoint before it pays for
    any target call. The client constructor refuses exactly what this reports.
    """
    try:
        check_target_url(base_url)
    except ValueError as exc:  # its text names the rule, never the URL
        return [str(exc) or "base_url is not an acceptable URL"]
    parts = urlsplit(base_url)
    if parts.query or parts.fragment:
        return ["base_url may not carry a query or fragment"]
    return []


def _check_endpoint(base_url: str, api_key: str) -> None:
    """Refuse a URL that could leak the key, or a key that could split a header."""
    problems = base_url_problems(base_url)
    if problems:
        raise ValueError(problems[0])
    if any(ord(ch) < MIN_PRINTABLE or ord(ch) == DEL for ch in api_key):
        raise ValueError("api_key contains control characters")


def _check_limits(timeout_s: float, total_timeout_s: float, max_attempts: int, body: int) -> None:
    if timeout_s <= 0:
        raise ValueError("timeout_s must be > 0")
    if total_timeout_s <= 0:
        raise ValueError("total_timeout_s must be > 0")
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    if body < 1:
        raise ValueError("max_body_bytes must be at least 1")


class OpenAICompatClient:
    """Chat completions client. ``json_schema`` maps to structured output.

    ``base_url`` must be https, or http on a loopback host, so the key never travels
    in clear text (``kasauti.models.check_target_url``). A 429, a 5xx, a timeout or a
    connection error is retried up to ``max_attempts`` calls in all, with capped
    exponential backoff and full jitter drawn from ``rng``; a ``Retry-After`` header
    sets the minimum wait, up to ``MAX_RETRY_AFTER_S``. Other 4xx are never retried.
    ``timeout_s`` bounds each network phase, ``total_timeout_s`` one whole attempt,
    and ``max_body_bytes`` the response body, counted as it is read. One ``complete``
    call is therefore bounded by about ``max_attempts * total_timeout_s`` plus
    ``(max_attempts - 1) * MAX_RETRY_AFTER_S`` of waiting (420 s with the defaults).
    Redirects are not followed. The default ``rng`` is seeded (0) so runs repeat;
    pass ``random.Random()`` to spread retries of parallel processes apart.
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        http: httpx.AsyncClient | None = None,
        timeout_s: float = 60,
        total_timeout_s: float = 120,
        max_attempts: int = 3,
        max_body_bytes: int = MAX_BODY_BYTES,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
    ) -> None:
        _check_limits(timeout_s, total_timeout_s, max_attempts, max_body_bytes)
        _check_endpoint(base_url, api_key)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._shown_url = base_url
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._total_timeout_s = total_timeout_s
        self._max_attempts = max_attempts
        self._max_body_bytes = max_body_bytes
        self._sleep = sleep
        # Retry jitter only, not a secret: seeded so the same run waits the same way.
        self._rng = rng if rng is not None else random.Random(0)  # noqa: S311
        self._owns_http = http is None
        # trust_env=False: no proxy from the environment and no .netrc credentials,
        # either of which could carry or replace the bearer key.
        self._http = http if http is not None else httpx.AsyncClient(trust_env=False)

    def __repr__(self) -> str:
        return f"OpenAICompatClient(base_url={self._shown_url!r}, api_key='***')"

    __str__ = __repr__

    @property
    def closed(self) -> bool:
        """True once the underlying HTTP client is closed."""
        return self._http.is_closed

    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        content = await self._with_retries(chat_body(model, system, user, json_schema))
        payload: Any = None
        decoded = True
        try:
            payload = json.loads(content)
        except (ValueError, RecursionError):
            decoded = False
        if not decoded:
            raise ModelClientError("model API response was not JSON")
        return message_content(payload)

    async def _with_retries(self, body: dict[str, Any]) -> bytes:
        last = _Transient("no attempt made")
        for attempt in range(1, self._max_attempts + 1):
            outcome = await self._attempt(body)
            if isinstance(outcome, bytes):
                return outcome
            last = outcome
            logger.warning(
                "model API attempt %d of %d failed: %s", attempt, self._max_attempts, last.reason
            )
            if attempt < self._max_attempts:
                await self._sleep(self._delay(attempt, last.retry_after))
        noun = "attempt" if self._max_attempts == 1 else "attempts"
        raise ModelClientError(f"{last.reason} (after {self._max_attempts} {noun})")

    def _delay(self, attempt: int, retry_after: float | None) -> float:
        """Full-jitter backoff, at least the server's ``Retry-After`` up to its cap."""
        ceiling = min(BACKOFF_CAP_S, BACKOFF_BASE_S * 2 ** (attempt - 1))
        jittered = self._rng.uniform(0.0, ceiling)
        if retry_after is None:
            return jittered
        return max(min(retry_after, MAX_RETRY_AFTER_S), jittered)

    async def _attempt(self, body: dict[str, Any]) -> bytes | _Transient:
        """One call. Returns the body or a retryable failure; raises a permanent one.

        Every ``ModelClientError`` is raised outside an ``except`` block, so it carries
        no exception context that could hold request headers.
        """
        failure = ""
        transient: _Transient | None = None
        try:
            async with asyncio.timeout(self._total_timeout_s):
                return await self._exchange(body)
        except TimeoutError:
            transient = _Transient(f"model API call timed out after {self._total_timeout_s}s")
        except httpx.TimeoutException:
            transient = _Transient(f"model API call timed out after {self._timeout_s}s")
        except httpx.TransportError as exc:
            transient = _Transient(f"model API call failed: {type(exc).__name__}")
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            failure = f"model API call failed: {type(exc).__name__}"
        if transient is not None:
            return transient
        logger.warning("%s", failure)
        raise ModelClientError(failure)

    async def _exchange(self, body: dict[str, Any]) -> bytes | _Transient:
        # identity: the byte cap counts what is stored, not a compressed size.
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        async with self._http.stream(
            "POST", self._url, json=body, headers=headers, timeout=self._timeout_s
        ) as response:
            status = response.status_code
            if _is_transient(status):
                wait = _retry_after(response.headers.get("retry-after"))
                return _Transient(f"model API returned HTTP {status}", wait)
            if status >= HTTP_REDIRECT:  # redirects are not followed: a 3xx is an error
                logger.warning("model API returned HTTP %d", status)
                raise ModelClientError(f"model API returned HTTP {status}")
            return await _read_capped(response, self._max_body_bytes)

    async def aclose(self) -> None:
        """Close the HTTP client if this object created it; a borrowed one stays open."""
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> OpenAICompatClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()
