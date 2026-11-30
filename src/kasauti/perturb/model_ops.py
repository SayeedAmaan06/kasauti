"""Model-backed perturbation operators: ``paraphrase`` and ``language_switch``.

They send the case input as JSON to a :class:`kasauti.protocols.ModelClient` and
expect the same JSON back with its prose reworded or translated. The reply must keep
every key, every list length and every non-string value; anything else is a
:class:`ModelVariantError`. ``generate`` caches the variants (see ``variant_cache``),
so a later run replays them with no client.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from kasauti.models import Case
from kasauti.perturb.operators import Path as PathT
from kasauti.perturb.operators import prose_paths
from kasauti.protocols import ModelClient
from kasauti.util import canonical_json

_RULES = (
    "You receive the input of a software test case as a JSON object. Return only a JSON "
    "object with exactly the same keys, nesting and list lengths. Copy every number, "
    "boolean, null, date, amount, code, identifier and any string that is not natural "
    "language exactly as it is. "
)
PARAPHRASE_SYSTEM = _RULES + (
    "Rewrite every natural-language string so it means exactly the same thing in "
    "different words. Do not add or drop facts."
)
LANGUAGE_SWITCH_SYSTEM = _RULES + (
    "Translate every natural-language string into {language}. Keep the meaning exactly. "
    "Keep digits as they are."
)
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class ModelVariantError(ValueError):
    """A model's reply could not be used as a variant of the case."""


@dataclass(frozen=True)
class ModelOperator:
    """One model-backed operator. ``name`` includes its parameter, e.g. ``language_switch:hi``."""

    name: str
    system: str

    def applies(self, case: Case) -> bool:
        return bool(prose_paths(case.input))

    async def variant(self, case: Case, client: ModelClient, model: str) -> dict[str, Any]:
        reply = await client.complete(model, self.system, canonical_json(case.input))
        return _parse_variant(reply, case, self.name)


def _parse_variant(reply: str, case: Case, op: str) -> dict[str, Any]:
    text = reply.strip()
    fenced = _FENCE.match(text)
    if fenced:
        text = fenced.group(1)
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ModelVariantError(f"{op} reply for case {case.id!r} is not valid JSON") from exc
    prose = set(prose_paths(case.input))
    if not isinstance(value, dict) or canonical_json(_skeleton(value, prose)) != canonical_json(
        _skeleton(case.input, prose)
    ):
        raise ModelVariantError(
            f"{op} reply for case {case.id!r} does not keep the input's keys, list "
            "lengths, non-string values and non-prose strings"
        )
    return value


def _skeleton(value: Any, prose: set[PathT], path: PathT = ()) -> Any:
    """The value with the source's prose strings blanked: what a variant must leave unchanged.

    Compared as canonical JSON, so ``1``, ``1.0`` and ``true`` stay distinct.
    """
    if isinstance(value, str):
        return "" if path in prose else value
    if isinstance(value, dict):
        return {k: _skeleton(v, prose, (*path, k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_skeleton(v, prose, (*path, i)) for i, v in enumerate(value)]
    return value


def _paraphrase(param: str | None) -> ModelOperator:
    if param is not None:
        raise ValueError("operator 'paraphrase' takes no parameter")
    return ModelOperator("paraphrase", PARAPHRASE_SYSTEM)


def _language_switch(param: str | None) -> ModelOperator:
    if not param:
        raise ValueError(
            "operator 'language_switch' needs a target language, e.g. 'language_switch:Hindi'"
        )
    return ModelOperator(f"language_switch:{param}", LANGUAGE_SWITCH_SYSTEM.format(language=param))


MODEL_OPERATORS: dict[str, Callable[[str | None], ModelOperator]] = {
    "paraphrase": _paraphrase,
    "language_switch": _language_switch,
}


def make_model_operator(name: str, param: str | None) -> ModelOperator:
    return MODEL_OPERATORS[name](param)
