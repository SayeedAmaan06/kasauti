"""Build invariance cases from real ones, and write them out.

An op is a name, optionally with one parameter after a colon: ``typos``,
``language_switch:Hindi``. A derived case has id ``<source id>~<op>``,
``derived_from`` set to the source id, the source's split and tags, an empty
``expected`` (the source's output is the reference), tier ``quality`` and cluster
``<source cluster>`` or ``case:<source id>`` (AGENTS.md "Units"), so a source and its
variants are one unit. A derived case is never ``safety``: the safety rule fails the
gate on any failed result, and N variants of a safety case would multiply the chances
for a flaky invariance result to block a merge.

Randomness is seeded per source case and op from ``seed``, so the result does not
depend on the order of ``cases``, of ``ops`` or of ``extra``. Model-backed ops run at
most ``concurrency`` requests at a time; the output order is case order then op
order whatever order the replies arrive in. They send the full case input to the
model (see ``model_ops``).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import random
import secrets
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from kasauti.models import Case
from kasauti.perturb.model_ops import (
    MODEL_OPERATORS,
    ModelOperator,
    ModelVariantError,
    check_variant,
    make_model_operator,
)
from kasauti.perturb.operators import OPERATORS
from kasauti.perturb.variant_cache import VariantCache, VariantCacheMiss
from kasauti.protocols import ModelClient, Perturbation
from kasauti.util import sha256_hex

log = logging.getLogger("kasauti.perturb.generate")

Operator = Perturbation | ModelOperator
DEFAULT_CONCURRENCY = 4
T = TypeVar("T")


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
    concurrency: int = DEFAULT_CONCURRENCY,
) -> list[Case]:
    """Derived cases for every case and op, in case order then op order.

    An op that does not apply to a case (nothing to perturb) is skipped for it.
    Model-backed ops read ``cache_path`` first; a cached variant whose shape no longer
    matches its source is treated as a miss. A miss with ``client=None`` raises
    :class:`VariantCacheMiss`.
    """
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    operators = _resolve(ops, extra or {})
    context = _model_context(operators, client, model, cache_path)
    jobs = [(case, op) for case in cases for op in operators]
    variants = await _bounded_gather(
        [functools.partial(_apply, op, case, seed, context) for case, op in jobs], concurrency
    )
    derived = [
        _as_derived(variant, case, op.name)
        for (case, op), variant in zip(jobs, variants, strict=True)
        if variant is not None
    ]
    log.debug("generated %d derived cases from %d sources", len(derived), len(cases))
    return derived


async def _bounded_gather(jobs: list[Callable[[], Awaitable[T]]], limit: int) -> list[T]:
    """Results in job order, at most ``limit`` running at once. A failure cancels the rest.

    Each job is a thunk, so its coroutine is created only once it holds a slot and a
    cancelled job never leaves an un-awaited coroutine behind.
    """
    import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

    gate = asyncio.Semaphore(limit)

    async def run(job: Callable[[], Awaitable[T]]) -> T:
        async with gate:
            return await job()

    tasks = [asyncio.ensure_future(run(job)) for job in jobs]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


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
    return case.model_copy(update={"input": await _model_variant(op, case, context)})


async def _model_variant(op: ModelOperator, case: Case, context: _ModelContext) -> dict[str, Any]:
    cached = context.cache.get(case, op.name, context.model, op.prompt_hash)
    if cached is not None:
        try:
            return check_variant(cached, case, op.name)
        except ModelVariantError:
            log.warning(
                "cached %s variant of case %r does not match its source; treating it as a miss",
                op.name,
                case.id,
            )
    if context.client is None:
        where = context.cache.path or "no cache file"
        raise VariantCacheMiss(
            f"no usable cached {op.name!r} variant of case {case.id!r} for model "
            f"{context.model!r} and the current prompt in {where}; pass a model client "
            "to generate it"
        )
    variant = await op.variant(case, context.client, context.model)
    context.cache.put(case, op.name, context.model, op.prompt_hash, variant)
    return variant


def _as_derived(variant: Case, source: Case, op: str) -> Case:
    return variant.model_copy(
        update={
            "id": f"{source.id}~{op}",
            "derived_from": source.id,
            "expected": {},
            "tier": "quality",
            "split": source.split,
            "tags": list(source.tags),
            "cluster": source.cluster or f"case:{source.id}",
        }
    )


def write_cases(cases: list[Case], path: Path) -> None:
    """Write ``cases`` as JSONL for ``kasauti perturb --out``.

    One case per line with sorted keys, fields left at their default omitted, UTF-8
    and LF line endings. The file is replaced atomically, so a reader never sees half.
    """
    rows = [case.model_dump(mode="json", exclude_defaults=True) for case in cases]
    text = "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    # A plain exclusive open, not mkstemp, so the file gets the usual umask mode.
    temp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with temp.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
