"""An optional ``ModelClient`` over litellm, for providers without an OpenAI-style API.

litellm is imported lazily, on the first call, so the core package never needs it.
Install it with ``pip install 'kasauti[litellm]'``.
"""

from __future__ import annotations

import importlib
import logging
from types import ModuleType, TracebackType
from typing import Any

from kasauti.clients.errors import ModelClientError
from kasauti.clients.openai_compat import chat_body, message_content

logger = logging.getLogger("kasauti.clients.litellm_client")

INSTALL_HINT = (
    "litellm is not installed. Install the optional extra: pip install 'kasauti[litellm]'"
)


def _import_litellm() -> ModuleType:
    try:
        return importlib.import_module("litellm")
    except ImportError:
        raise ImportError(INSTALL_HINT) from None


def _as_mapping(response: Any) -> Any:
    """litellm returns a pydantic-like ``ModelResponse``; turn it into plain data."""
    dump = getattr(response, "model_dump", None)
    return dump() if callable(dump) else response


class LiteLLMClient:
    """Routes calls through ``litellm.acompletion``. The key never leaves the call."""

    def __init__(self, *, api_key: str | None = None, timeout_s: float = 60) -> None:
        self._api_key = api_key
        self._timeout_s = timeout_s

    def __repr__(self) -> str:
        shown = "'***'" if self._api_key else "None"
        return f"LiteLLMClient(api_key={shown})"

    async def complete(
        self,
        model: str,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        litellm = _import_litellm()
        # litellm's debug output can echo request details, the key included.
        if hasattr(litellm, "suppress_debug_info"):
            setattr(litellm, "suppress_debug_info", True)  # noqa: B010
        kwargs = chat_body(model, system, user, json_schema)
        kwargs["timeout"] = self._timeout_s
        if self._api_key:
            kwargs["api_key"] = self._api_key
        failure = ""
        response: Any = None
        try:
            response = await litellm.acompletion(**kwargs)
        except Exception as exc:
            failure = type(exc).__name__
        if failure:
            # Raised outside the except block so no exception context is attached.
            logger.warning("litellm call failed: %s", failure)
            raise ModelClientError(f"litellm call failed: {failure}")
        return message_content(_as_mapping(response))

    async def aclose(self) -> None:
        """Nothing to release: litellm manages its own connections."""

    async def __aenter__(self) -> LiteLLMClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()
