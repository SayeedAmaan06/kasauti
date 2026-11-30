"""A ``ModelClient`` over any OpenAI-compatible chat completions endpoint.

The API key is held privately, sent only in the ``Authorization`` header, and never
appears in an exception, ``repr`` or log line. Errors are raised as
``ModelClientError`` with the original exception dropped (``from None``), because
httpx exception text can echo request details.
"""

from __future__ import annotations

import json
import logging
from types import TracebackType
from typing import Any

import httpx

from kasauti.clients.errors import ModelClientError

logger = logging.getLogger("kasauti.clients.openai_compat")

SCHEMA_NAME = "kasauti_response"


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


class OpenAICompatClient:
    """Chat completions client. ``json_schema`` maps to structured output."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        http: httpx.AsyncClient | None = None,
        timeout_s: float = 60,
    ) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be > 0")
        self._url = base_url.rstrip("/") + "/chat/completions"
        # Shown in repr only, with any user:password part removed.
        self._shown_url = str(httpx.URL(base_url).copy_with(username=None, password=None))
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._owns_http = http is None
        self._http = http if http is not None else httpx.AsyncClient()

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
        response = await self._post(chat_body(model, system, user, json_schema))
        if response.status_code >= 400:
            logger.warning("model API returned HTTP %d", response.status_code)
            raise ModelClientError(f"model API returned HTTP {response.status_code}")
        payload: Any = None
        decoded = True
        try:
            payload = json.loads(response.content)
        except (ValueError, RecursionError):
            decoded = False
        if not decoded:
            raise ModelClientError("model API response was not JSON")
        return message_content(payload)

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        failure: str
        try:
            return await self._http.post(
                self._url, json=body, headers=headers, timeout=self._timeout_s
            )
        except httpx.TimeoutException:
            failure = f"model API call timed out after {self._timeout_s}s"
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            failure = f"model API call failed: {type(exc).__name__}"
        # Raised here, outside the except blocks, so no exception context is attached.
        logger.warning("%s", failure)
        raise ModelClientError(failure)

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
