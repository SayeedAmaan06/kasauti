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
    try:
        trace = [TraceEvent.model_validate(event) for event in trace_raw]
    except ValidationError:
        raise EnvelopeError("_kasauti.trace holds an invalid trace event") from None
    return output, trace, float(cost)


def build_output(case: Case, trial: int, raw: Any, latency_ms: float) -> CaseOutput:
    """Turn a target's raw JSON value into a ``CaseOutput``, unwrapping the envelope."""
    try:
        output, trace, cost = split_envelope(raw)
    except EnvelopeError as exc:
        return error_output(case, trial, str(exc), latency_ms)
    try:
        # Outputs are written to run files and the cache: they must be JSON.
        json.dumps(output)
    except (TypeError, ValueError, RecursionError) as exc:
        message = f"target output is not JSON-serialisable: {type(exc).__name__}"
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
