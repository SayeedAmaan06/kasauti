"""Shared helpers for targets: the ``_kasauti`` envelope, timing and error outputs."""

from __future__ import annotations

import json
import math
import time
from typing import Any

from pydantic import ValidationError

from kasauti.models import Case, CaseOutput, TraceEvent

ENVELOPE_KEY = "_kasauti"
# How much of a non-JSON reply an error message may quote.
PREVIEW_CHARS = 200
# Most trace events one output's ``_kasauti.trace`` may carry.
MAX_TRACE_EVENTS = 500
# Largest single trace event, measured as UTF-8 JSON. 500 events of this size
# stay under the cache's ``MAX_CACHE_FILE_BYTES``.
MAX_TRACE_EVENT_BYTES = 64 * 1024


class EnvelopeError(ValueError):
    """The reserved ``_kasauti`` key holds something other than trace and cost."""


def now() -> float:
    return time.perf_counter()


def elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


def error_output(case: Case, trial: int, message: str, latency_ms: float = 0.0) -> CaseOutput:
    return CaseOutput(case_id=case.id, trial=trial, error=message, latency_ms=latency_ms)


def split_envelope(raw: Any) -> tuple[Any, list[TraceEvent], float]:
    """Remove ``_kasauti`` from an object output; return output, trace and cost."""
    if not isinstance(raw, dict) or ENVELOPE_KEY not in raw:
        return raw, [], 0.0
    meta = raw[ENVELOPE_KEY]
    output = {k: v for k, v in raw.items() if k != ENVELOPE_KEY}
    if not isinstance(meta, dict) or set(meta) - {"trace", "cost_usd"}:
        raise EnvelopeError("_kasauti must be an object with only 'trace' and 'cost_usd'")
    trace_raw = meta.get("trace", [])
    cost = meta.get("cost_usd", 0.0)
    if not isinstance(trace_raw, list):
        raise EnvelopeError("_kasauti.trace must be a list")
    if isinstance(cost, bool) or not isinstance(cost, int | float):
        raise EnvelopeError("_kasauti.cost_usd must be a non-negative number")
    if not math.isfinite(cost) or cost < 0:
        raise EnvelopeError("_kasauti.cost_usd must be a non-negative number")
    return output, _validate_trace(trace_raw), float(cost)


def _event_bytes(event: Any) -> int:
    try:
        return len(json.dumps(event, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError, RecursionError):
        raise EnvelopeError("_kasauti.trace holds an invalid trace event") from None


def _check_finite(event: Any) -> None:
    """A trace event holding NaN or Infinity would be cached as ``null``: refuse it."""
    try:
        json.dumps(event, allow_nan=False)
    except ValueError:
        raise EnvelopeError("_kasauti.trace holds a non-finite number (NaN or Infinity)") from None


def _validate_trace(trace_raw: list[Any]) -> list[TraceEvent]:
    """Validated events, within ``MAX_TRACE_EVENTS`` and ``MAX_TRACE_EVENT_BYTES``."""
    if len(trace_raw) > MAX_TRACE_EVENTS:
        raise EnvelopeError(
            f"_kasauti.trace has more than MAX_TRACE_EVENTS ({MAX_TRACE_EVENTS}) events"
        )
    for event in trace_raw:
        if _event_bytes(event) > MAX_TRACE_EVENT_BYTES:
            raise EnvelopeError(
                f"a _kasauti.trace event exceeds MAX_TRACE_EVENT_BYTES ({MAX_TRACE_EVENT_BYTES})"
            )
        _check_finite(event)
    try:
        return [TraceEvent.model_validate(event) for event in trace_raw]
    except ValidationError:
        raise EnvelopeError("_kasauti.trace holds an invalid trace event") from None


def _json_problem(output: Any) -> str | None:
    """Why ``output`` cannot be stored as strict JSON, or ``None`` when it can.

    Outputs are written to run files and the cache. NaN and Infinity are refused:
    pydantic would write them as ``null``, so a cached output would differ from
    the live one.
    """
    try:
        json.dumps(output, allow_nan=False)
    except ValueError as exc:
        try:
            json.dumps(output)
        except (TypeError, ValueError, RecursionError):
            return f"target output is not JSON-serialisable: {type(exc).__name__}"
        return "target output holds a non-finite number (NaN or Infinity)"
    except (TypeError, RecursionError) as exc:
        return f"target output is not JSON-serialisable: {type(exc).__name__}"
    return None


def build_output(case: Case, trial: int, raw: Any, latency_ms: float) -> CaseOutput:
    """Turn a target's raw JSON value into a ``CaseOutput``, unwrapping the envelope."""
    try:
        output, trace, cost = split_envelope(raw)
    except EnvelopeError as exc:
        return error_output(case, trial, str(exc), latency_ms)
    message = _json_problem(output)
    if message is not None:
        return error_output(case, trial, message, latency_ms)
    return CaseOutput(
        case_id=case.id,
        trial=trial,
        output=output,
        trace=trace,
        cost_usd=cost,
        latency_ms=latency_ms,
    )


def unwrap(out: CaseOutput) -> CaseOutput:
    """Apply the envelope rule to an output a custom target built itself."""
    if out.error is not None or not isinstance(out.output, dict):
        return out
    if ENVELOPE_KEY not in out.output:
        return out
    try:
        output, trace, cost = split_envelope(out.output)
    except EnvelopeError as exc:
        return out.model_copy(update={"output": None, "error": str(exc)})
    return out.model_copy(
        update={"output": output, "trace": [*out.trace, *trace], "cost_usd": out.cost_usd + cost}
    )


def preview(text: str) -> str:
    """The first ``PREVIEW_CHARS`` characters, for a 'not JSON' message."""
    return text[:PREVIEW_CHARS]
