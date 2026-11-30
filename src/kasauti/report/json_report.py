"""The machine-readable report: the comparison, the verdict and both manifests."""

from __future__ import annotations

import json
import math

from kasauti.models import SCHEMA_VERSION, Comparison, RunManifest, Verdict

# A JSON value as produced by ``model_dump(mode="json")``.
JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]


def render_json(cmp: Comparison, verdict: Verdict, manifests: dict[str, RunManifest]) -> str:
    """Stable JSON: sorted keys, two-space indent, trailing newline, no NaN."""
    report: dict[str, JsonValue] = {
        "schema_version": SCHEMA_VERSION,
        "verdict": verdict.model_dump(mode="json"),
        "comparison": cmp.model_dump(mode="json"),
        "manifests": {name: m.model_dump(mode="json") for name, m in sorted(manifests.items())},
    }
    text = json.dumps(
        _finite(report), sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False
    )
    return text + "\n"


def _finite(value: JsonValue) -> JsonValue:
    """Replace NaN and infinities, which JSON cannot hold, with null."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _finite(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_finite(item) for item in value]
    return value
