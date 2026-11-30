"""Trace vocabulary: TraceEvent mapped to OpenTelemetry GenAI attribute names."""

from __future__ import annotations

import re
from typing import get_args

import pytest

from kasauti.models import TraceEvent, TraceKind
from kasauti.otel import KIND_KEY, OTEL_GENAI_SEMCONV_VERSION, to_otel

ALL_KINDS: tuple[str, ...] = get_args(TraceKind)
ATTR_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)+$")


def _event(kind: str, **kw: object) -> TraceEvent:
    return TraceEvent.model_validate({"kind": kind, "name": "thing", **kw})


def test_version_is_pinned() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", OTEL_GENAI_SEMCONV_VERSION)


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_every_kind_maps_and_records_its_kind(kind: str) -> None:
    attrs = to_otel(_event(kind))
    assert attrs[KIND_KEY] == kind
    assert all(ATTR_NAME.match(key) for key in attrs), attrs


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_content_is_left_out_by_default(kind: str) -> None:
    attrs = to_otel(_event(kind, args={"x": 1}, text="secret output"))
    assert "secret output" not in repr(attrs)
    assert "gen_ai.tool.call.arguments" not in attrs
    assert "gen_ai.output.messages" not in attrs


def test_llm_call_maps_to_chat() -> None:
    event = _event(
        "llm_call",
        name="gemini-2.5-flash",
        text="hello",
        args={"messages": [{"role": "user", "content": "hi"}]},
        attrs={"input_tokens": 12, "output_tokens": 3, "provider": "gcp.gemini"},
    )
    attrs = to_otel(event, include_content=True)
    assert attrs["gen_ai.operation.name"] == "chat"
    assert attrs["gen_ai.request.model"] == "gemini-2.5-flash"
    assert attrs["gen_ai.usage.input_tokens"] == 12
    assert attrs["gen_ai.usage.output_tokens"] == 3
    assert attrs["gen_ai.provider.name"] == "gcp.gemini"
    assert attrs["gen_ai.input.messages"] == [{"role": "user", "content": "hi"}]
    assert attrs["gen_ai.output.messages"] == [
        {"role": "assistant", "parts": [{"type": "text", "content": "hello"}]}
    ]


def test_llm_call_without_messages_or_text_has_no_content_keys() -> None:
    attrs = to_otel(_event("llm_call", args={"temperature": 0}), include_content=True)
    assert "gen_ai.input.messages" not in attrs
    assert "gen_ai.output.messages" not in attrs


def test_tool_call_maps_to_execute_tool() -> None:
    event = _event(
        "tool_call",
        name="lookup_vendor",
        args={"gstin": "29ABCDE1234F1Z5"},
        text='{"ok": true}',
        attrs={"call_id": "c1"},
    )
    attrs = to_otel(event, include_content=True)
    assert attrs["gen_ai.operation.name"] == "execute_tool"
    assert attrs["gen_ai.tool.name"] == "lookup_vendor"
    assert attrs["gen_ai.tool.call.id"] == "c1"
    assert attrs["gen_ai.tool.call.arguments"] == {"gstin": "29ABCDE1234F1Z5"}
    assert attrs["gen_ai.tool.call.result"] == '{"ok": true}'


def test_write_is_a_tool_execution_marked_as_write() -> None:
    attrs = to_otel(_event("write", name="save_bill", args={"id": 1}), include_content=True)
    assert attrs["gen_ai.operation.name"] == "execute_tool"
    assert attrs["gen_ai.tool.name"] == "save_bill"
    assert attrs[KIND_KEY] == "write"
    assert attrs["gen_ai.tool.call.arguments"] == {"id": 1}


def test_approval_has_no_genai_operation() -> None:
    attrs = to_otel(_event("approval", name="save_bill", args={"by": "ops"}), include_content=True)
    assert "gen_ai.operation.name" not in attrs
    assert attrs["gen_ai.tool.name"] == "save_bill"
    assert attrs["kasauti.approval.args"] == {"by": "ops"}


def test_attrs_already_in_semconv_pass_through_and_others_are_namespaced() -> None:
    event = _event(
        "llm_call",
        attrs={"gen_ai.response.id": "r1", "Custom Key": 1, "kasauti.retry": 2},
    )
    attrs = to_otel(event, include_content=True)
    assert attrs["gen_ai.response.id"] == "r1"
    assert attrs["kasauti.retry"] == 2
    assert attrs["kasauti.attr.custom_key"] == 1


def test_only_allowlisted_metadata_survives_without_content() -> None:
    event = _event(
        "llm_call",
        attrs={
            "gen_ai.response.id": "r1",
            "gen_ai.tool.definitions": [{"name": "t"}],
            "prompt": "case text",
            "GEN_AI.INPUT.MESSAGES": ["case text"],
            "kasauti.note": "case text",
        },
    )
    attrs = to_otel(event)
    assert attrs["gen_ai.response.id"] == "r1"
    assert "case text" not in repr(attrs)
    assert "gen_ai.tool.definitions" not in attrs


def test_mapped_fields_win_over_conflicting_attrs() -> None:
    event = _event("tool_call", name="real", attrs={"gen_ai.tool.name": "fake"})
    assert to_otel(event)["gen_ai.tool.name"] == "real"


def test_unknown_kind_is_refused() -> None:
    event = TraceEvent.model_construct(
        kind="teleport",  # type: ignore[arg-type]  # an invalid kind on purpose
        name="x",
        args={},
        text="",
        attrs={},
    )
    with pytest.raises(ValueError, match="teleport"):
        to_otel(event)


def test_content_keys_in_attrs_are_dropped_by_default() -> None:
    event = _event("llm_call", attrs={"gen_ai.output.messages": ["leak"], "seed": 7})
    attrs = to_otel(event)
    assert "gen_ai.output.messages" not in attrs
    assert attrs["gen_ai.request.seed"] == 7
    assert to_otel(event, include_content=True)["gen_ai.output.messages"] == ["leak"]


def test_input_event_is_not_mutated() -> None:
    event = _event("llm_call", attrs={"input_tokens": 1})
    before = event.model_dump()
    to_otel(event, include_content=True)
    assert event.model_dump() == before
