"""Map Kasauti trace events to OpenTelemetry GenAI semantic-convention attributes.

Pinned version: the OpenTelemetry GenAI semantic conventions **v0.1.0**, released
on 21 Nov 2026 from ``open-telemetry/semantic-conventions-genai`` (schema URL
``https://opentelemetry.io/schemas/semconv-genai-dev/0.1.0-dev``, built on the core
``open-telemetry/semantic-conventions`` v1.45.0). From core v1.45.0 the ``gen_ai.*``
attributes are marked "moved" to that repository, so the GenAI repository is the
source of truth.

Verified online on 1 Dec 2026 by reading ``model/gen-ai/registry.yaml`` at tag
``v0.1.0`` with ``gh api``. Every ``gen_ai.*`` name used below appears there. All of
them have ``development`` stability, so a later version may rename them: change the
pin and the table together.

Mapping:

========== ========================= ===================================================
kind       ``gen_ai.operation.name`` other attributes
========== ========================= ===================================================
llm_call   ``chat``                  ``name`` is ``gen_ai.request.model``
tool_call  ``execute_tool``          ``name`` is ``gen_ai.tool.name``
write      ``execute_tool``          as tool_call; ``kasauti.event.kind`` says ``write``
approval   (none: no GenAI term)     ``name`` is ``gen_ai.tool.name`` it approves
========== ========================= ===================================================

Every result carries ``kasauti.event.kind``. Entries of ``TraceEvent.attrs`` are
passed through when their key is already a ``gen_ai.*`` or ``kasauti.*`` name,
translated when it is a known short alias (``input_tokens``, ``provider``, ...), and
otherwise namespaced as ``kasauti.attr.<key>``. Fields mapped from the event itself
win over a conflicting ``attrs`` entry.

Content is left out unless ``include_content=True``: ``args`` and ``text``
(messages, tool arguments and results), and every ``attrs`` entry outside the
allowlist ``METADATA_KEYS`` (including all ``kasauti.attr.*`` names). The conventions
make content capture opt-in, and Kasauti never exports case inputs or model outputs
by default.
"""

from __future__ import annotations

import re
from typing import Any, Final

from kasauti.models import TraceEvent

OTEL_GENAI_SEMCONV_VERSION: Final = "0.1.0"
OTEL_GENAI_SCHEMA_URL: Final = "https://opentelemetry.io/schemas/semconv-genai-dev/0.1.0-dev"

KIND_KEY: Final = "kasauti.event.kind"
OPERATION: Final = "gen_ai.operation.name"
REQUEST_MODEL: Final = "gen_ai.request.model"
TOOL_NAME: Final = "gen_ai.tool.name"
TOOL_ARGS: Final = "gen_ai.tool.call.arguments"
TOOL_RESULT: Final = "gen_ai.tool.call.result"
INPUT_MESSAGES: Final = "gen_ai.input.messages"
OUTPUT_MESSAGES: Final = "gen_ai.output.messages"
APPROVAL_ARGS: Final = "kasauti.approval.args"

_OPERATIONS: Final[dict[str, str | None]] = {
    "llm_call": "chat",
    "tool_call": "execute_tool",
    "write": "execute_tool",
    "approval": None,
}

# Short keys a target may put in ``TraceEvent.attrs``, and their convention names.
ATTR_ALIASES: Final[dict[str, str]] = {
    "provider": "gen_ai.provider.name",
    "response_model": "gen_ai.response.model",
    "response_id": "gen_ai.response.id",
    "finish_reasons": "gen_ai.response.finish_reasons",
    "input_tokens": "gen_ai.usage.input_tokens",
    "output_tokens": "gen_ai.usage.output_tokens",
    "reasoning_tokens": "gen_ai.usage.reasoning.output_tokens",
    "cache_read_tokens": "gen_ai.usage.cache_read.input_tokens",
    "temperature": "gen_ai.request.temperature",
    "max_tokens": "gen_ai.request.max_tokens",
    "top_p": "gen_ai.request.top_p",
    "seed": "gen_ai.request.seed",
    "call_id": "gen_ai.tool.call.id",
    "tool_type": "gen_ai.tool.type",
    "conversation_id": "gen_ai.conversation.id",
    "agent_name": "gen_ai.agent.name",
}

# With content off, only these names survive from ``attrs``: scalar metadata that
# cannot hold case data. Anything else a target puts in ``attrs`` (messages, prompts,
# tool definitions, ``kasauti.attr.*``) is treated as content.
METADATA_KEYS: Final = frozenset(
    {
        *ATTR_ALIASES.values(),
        OPERATION,
        REQUEST_MODEL,
        TOOL_NAME,
        "gen_ai.agent.id",
        "gen_ai.agent.version",
        "gen_ai.data_source.id",
        "gen_ai.output.type",
        "gen_ai.prompt.name",
        "gen_ai.prompt.version",
        "gen_ai.request.choice.count",
        "gen_ai.request.frequency_penalty",
        "gen_ai.request.presence_penalty",
        "gen_ai.request.stream",
        "gen_ai.request.top_k",
        "gen_ai.response.status",
        "gen_ai.response.time_to_first_chunk",
        "gen_ai.usage.cache_write.input_tokens",
        "gen_ai.evaluation.name",
        "gen_ai.evaluation.score.label",
        "gen_ai.evaluation.score.value",
    }
)

_PASS_THROUGH: Final = ("gen_ai.", "kasauti.")
_NOT_ATTR_CHAR: Final = re.compile(r"[^a-z0-9_.]+")


def _attr_key(key: str) -> str:
    if key.startswith(_PASS_THROUGH):
        return key
    if key in ATTR_ALIASES:
        return ATTR_ALIASES[key]
    cleaned = _NOT_ATTR_CHAR.sub("_", key.strip().lower()).strip("._") or "unnamed"
    return f"kasauti.attr.{cleaned}"


def _from_attrs(event: TraceEvent) -> dict[str, Any]:
    return {_attr_key(key): value for key, value in event.attrs.items()}


def _content(event: TraceEvent) -> dict[str, Any]:
    if event.kind == "llm_call":
        found: dict[str, Any] = {}
        if "messages" in event.args:
            found[INPUT_MESSAGES] = event.args["messages"]
        if event.text:
            found[OUTPUT_MESSAGES] = [
                {"role": "assistant", "parts": [{"type": "text", "content": event.text}]}
            ]
        return found
    if event.kind == "approval":
        return {APPROVAL_ARGS: event.args} if event.args else {}
    found = {TOOL_ARGS: event.args} if event.args else {}
    if event.text:
        found[TOOL_RESULT] = event.text
    return found


def _mapped(event: TraceEvent) -> dict[str, Any]:
    if event.kind not in _OPERATIONS:
        raise ValueError(f"unknown trace event kind {event.kind!r}")
    mapped: dict[str, Any] = {KIND_KEY: event.kind}
    operation = _OPERATIONS[event.kind]
    if operation is not None:
        mapped[OPERATION] = operation
    name_key = REQUEST_MODEL if event.kind == "llm_call" else TOOL_NAME
    mapped[name_key] = event.name
    return mapped


def to_otel(event: TraceEvent, *, include_content: bool = False) -> dict[str, Any]:
    """Return the OpenTelemetry GenAI attributes for one trace event.

    The event is not changed. ``include_content`` adds messages, tool arguments and
    tool results; leave it off unless the destination may hold case data.
    """
    attrs = _from_attrs(event)
    if include_content:
        attrs.update(_content(event))
    else:
        attrs = {key: value for key, value in attrs.items() if key in METADATA_KEYS}
    attrs.update(_mapped(event))
    return attrs
