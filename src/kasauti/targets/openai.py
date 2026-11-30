"""The ``openai`` target: one OpenAI-compatible chat-completions call over httpx.

Reads ``input["prompt"]`` or ``input["messages"]`` and returns ``{"text": ...}``
with one ``llm_call`` trace event whose ``args`` hold the request (``messages``
and ``model``) and whose ``text`` holds the reply. The API key comes only from
the variable named by ``api_key_env`` (which ``TargetSpec`` keeps on the env
allowlist, sent only over https or to loopback); without one, no
``Authorization`` header is sent.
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


_USAGE_KEYS = (("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"))


def _reply_attrs(body: dict[str, Any]) -> dict[str, Any]:
    """The served model and token counts, each only when the reply carries it."""
    attrs: dict[str, Any] = {}
    if isinstance(body.get("model"), str):
        attrs["model"] = body["model"]
    usage = body.get("usage")
    if isinstance(usage, dict):
        for source, name in _USAGE_KEYS:
            count = usage.get(source)
            if isinstance(count, int) and not isinstance(count, bool):
                attrs[name] = count
    return attrs


def parse_reply(body: Any) -> tuple[str, dict[str, Any]]:
    """The reply text and its attrs. Raises ``ValueError`` on a malformed body."""
    try:
        text = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("openai reply has no choices[0].message.content") from None
    if not isinstance(text, str):
        raise ValueError("openai reply content is not a string")
    return text, _reply_attrs(body)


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
        # trust_env=False: proxy and CA variables, and .netrc, must not redirect a request
        # that carries the API key.
        self._client = client or httpx.AsyncClient(trust_env=False)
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
        # Trace vocabulary: args is what was sent to the model, text is its reply.
        event = TraceEvent(
            kind="llm_call",
            name=self._model,
            args=payload,
            text=text,
            attrs={"model": self._model, **attrs},
        )
        return CaseOutput(
            case_id=case.id, trial=trial, output={"text": text}, trace=[event], latency_ms=latency
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()
