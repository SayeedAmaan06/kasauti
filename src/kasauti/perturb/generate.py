"""Build invariance cases from real ones.

An op is a name, optionally with one parameter after a colon: ``typos``,
``language_switch:Hindi``. A derived case has id ``<source id>~<op>``,
``derived_from`` set to the source id, the source's tier, split and tags, the
source's cluster (or the source id when it has none, so all variants of one source
count as one unit), and an empty ``expected``: the source's output is the reference.

Randomness is seeded per source case and op from ``seed``, so the result does not
depend on the order of ``cases``, of ``ops`` or of ``extra``.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from kasauti.models import Case
from kasauti.perturb.model_ops import MODEL_OPERATORS, ModelOperator, make_model_operator
from kasauti.perturb.operators import OPERATORS
from kasauti.perturb.variant_cache import VariantCache, VariantCacheMiss
from kasauti.protocols import ModelClient, Perturbation
from kasauti.util import sha256_hex

log = logging.getLogger("kasauti.perturb.generate")

Operator = Perturbation | ModelOperator


@dataclass(frozen=True)
class _ModelContext:
    client: ModelClient | None
    model: str
    cache: VariantCache


async def generate(
    cases: list[Case],
    ops: list[str],
    *,
    seed: int,
    client: ModelClient | None = None,
    model: str | None = None,
    cache_path: Path | None = None,
    extra: Mapping[str, Perturbation] | None = None,
) -> list[Case]:
    """Derived cases for every case and op, in case order then op order.

    An op that does not apply to a case (nothing to perturb) is skipped for it.
    Model-backed ops read ``cache_path`` first; a miss with ``client=None`` raises
    :class:`VariantCacheMiss`.
    """
    operators = _resolve(ops, extra or {})
    context = _model_context(operators, client, model, cache_path)
    derived: list[Case] = []
    for case in cases:
        for op in operators:
            variant = await _apply(op, case, seed, context)
            if variant is not None:
                derived.append(_as_derived(variant, case, op.name))
    log.debug("generated %d derived cases from %d sources", len(derived), len(cases))
    return derived


def _resolve(ops: list[str], extra: Mapping[str, Perturbation]) -> list[Operator]:
    duplicates = sorted({op for op in ops if ops.count(op) > 1})
    if duplicates:
        raise ValueError(f"perturbation op(s) listed more than once: {', '.join(duplicates)}")
    operators = [_resolve_one(op, extra) for op in ops]
    names = [op.name for op in operators]
    clashing = sorted({n for n in names if names.count(n) > 1})
    if clashing:
        raise ValueError(f"operators share a name, so derived ids would clash: {clashing}")
    return operators


def _resolve_one(op: str, extra: Mapping[str, Perturbation]) -> Operator:
    name, sep, param = op.partition(":")
    if name in MODEL_OPERATORS:
        return make_model_operator(name, param if sep else None)
    rule = extra.get(name)
    if rule is None and name in OPERATORS:
        rule = OPERATORS[name]()
    if rule is None:
        known = sorted({*OPERATORS, *MODEL_OPERATORS, *extra})
        raise ValueError(f"unknown perturbation {name!r}; known: {', '.join(known)}")
    if sep:
        raise ValueError(f"operator {name!r} takes no parameter")
    return rule


def _model_context(
    operators: list[Operator],
    client: ModelClient | None,
    model: str | None,
    cache_path: Path | None,
) -> _ModelContext | None:
    if not any(isinstance(op, ModelOperator) for op in operators):
        return None
    if not model:
        raise ValueError("model-backed perturbations (paraphrase, language_switch) need a model")
    return _ModelContext(client=client, model=model, cache=VariantCache(cache_path))


def _rng(seed: int, case_id: str, op: str) -> random.Random:
    digest = sha256_hex(f"{seed}\x1f{case_id}\x1f{op}")
    return random.Random(int(digest[:16], 16))  # noqa: S311 - test data, not security


async def _apply(op: Operator, case: Case, seed: int, context: _ModelContext | None) -> Case | None:
    if not isinstance(op, ModelOperator):
        return op.apply(case, _rng(seed, case.id, op.name))
    if context is None or not op.applies(case):
        return None
    cached = context.cache.get(case, op.name, context.model)
    if cached is not None:
        return case.model_copy(update={"input": cached})
    if context.client is None:
        where = context.cache.path or "no cache file"
        raise VariantCacheMiss(
            f"no cached {op.name!r} variant of case {case.id!r} for model "
            f"{context.model!r} in {where}; pass a model client to generate it"
        )
    variant = await op.variant(case, context.client, context.model)
    context.cache.put(case, op.name, context.model, variant)
    return case.model_copy(update={"input": variant})


def _as_derived(variant: Case, source: Case, op: str) -> Case:
    return variant.model_copy(
        update={
            "id": f"{source.id}~{op}",
            "derived_from": source.id,
            "expected": {},
            "tier": source.tier,
            "split": source.split,
            "tags": list(source.tags),
            "cluster": source.cluster or source.id,
        }
    )
