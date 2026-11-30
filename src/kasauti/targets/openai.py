"""The ``openai`` target: one OpenAI-compatible chat-completions call over httpx.

Reads ``input["prompt"]`` or ``input["messages"]`` and returns ``{"text": ...}``
with one ``llm_call`` trace event. The API key comes from the variable named by
``api_key_env``; without one, no ``Authorization`` header is sent.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx

from kasauti.models import Case, CaseOutput, TargetSpec, TraceEvent
from kasauti.targets.envelope import elapsed_ms, error_output, now
from kasauti.targets.httpcall import Sleep, post_json

DEFAULT_BASE_URL = "https://api.openai.com/v1"


class InputError(ValueError):
    """The case input has neither a usable ``prompt`` nor ``messages``."""


def build_messages(case_input: dict[str, Any], system: str | None) -> list[dict[str, Any]]:
    if isinstance(case_input.get("messages"), list):
        messages: list[dict[str, Any]] = list(case_input["messages"])
    elif isinstance(case_input.get("prompt"), str):
        messages = [{"role": "user", "content": case_input["prompt"]}]
    else:
        raise InputError("openai target needs input 'prompt' (string) or 'messages' (list)")
    if system:
        return [{"role": "system", "content": system}, *messages]
    return messages


def parse_reply(body: Any) -> tuple[str, dict[str, Any]]:
    """The reply text and token usage. Raises ``ValueError`` on a malformed body."""
    try:
        text = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("openai reply has no choices[0].message.content") from None
    if not isinstance(text, str):
        raise ValueError("openai reply content is not a string")
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    attrs = {
        "input_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
    }
    return text, attrs


class OpenAITarget:
    def __init__(
        self,
        spec: TargetSpec,
        client: httpx.AsyncClient | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._spec = spec
        self._model = spec.model or ""
        self._url = (spec.url or DEFAULT_BASE_URL).rstrip("/") + "/chat/completions"
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient()
        self._sleep = sleep

    def _headers(self) -> dict[str, str]:
        name = self._spec.api_key_env
        if name is None:
            return {}
        key = os.environ.get(name)
        if not key:
            raise InputError("the api_key_env variable is not set")
        return {"Authorization": f"Bearer {key}"}

    async def call(self, case: Case, trial: int) -> CaseOutput:
        start = now()
        try:
            messages = build_messages(case.input, self._spec.system)
            headers = self._headers()
        except InputError as exc:
            return error_output(case, trial, str(exc), elapsed_ms(start))
        payload = {"model": self._model, "messages": messages}
        result = await post_json(
            self._client,
            self._url,
            payload,
            headers=headers,
            timeout_s=self._spec.timeout_s,
            retries=self._spec.retries,
            sleep=self._sleep,
        )
        latency = elapsed_ms(start)
        if result.error is not None:
            return error_output(case, trial, result.error, latency)
        try:
            text, attrs = parse_reply(result.body)
        except ValueError as exc:
            return error_output(case, trial, str(exc), latency)
        event = TraceEvent(
            kind="llm_call", name=self._model, text=text, attrs={"model": self._model, **attrs}
        )
        return CaseOutput(
            case_id=case.id, trial=trial, output={"text": text}, trace=[event], latency_ms=latency
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
