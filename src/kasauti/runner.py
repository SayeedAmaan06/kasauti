"""Run a suite's cases against a target, with trials, a concurrency cap and a cache.

Cache reads and writes run in worker threads so file I/O never blocks the event
loop. An unexpected exception inside one job becomes that job's
``CaseOutput.error`` (naming the exception type only) and never loses the
other results.
"""

from __future__ import annotations

import asyncio
import logging

from kasauti.cache import Cache, cache_key
from kasauti.models import Case, CaseOutput, SuiteConfig
from kasauti.protocols import Target
from kasauti.targets.envelope import unwrap

log = logging.getLogger("kasauti.runner")

CACHE_MISS = "cache miss"


async def _call_target(
    target: Target, case: Case, trial: int, slots: asyncio.Semaphore
) -> CaseOutput:
    async with slots:
        try:
            out = await target.call(case, trial)
        except Exception as exc:
            # The Target contract says call never raises; hold the line if one does.
            log.warning("target raised %s on a call", type(exc).__name__)
            return CaseOutput(
                case_id=case.id, trial=trial, error=f"target raised {type(exc).__name__}"
            )
    if not isinstance(out, CaseOutput):
        return CaseOutput(case_id=case.id, trial=trial, error="target returned no CaseOutput")
    return unwrap(out.model_copy(update={"case_id": case.id, "trial": trial}))


def _key(fingerprint: str, case: Case, trial: int) -> str | None:
    """The cache key, or None when the case input cannot be hashed (not JSON)."""
    try:
        return cache_key(fingerprint, case, trial)
    except (TypeError, ValueError) as exc:
        log.warning("case input is not cacheable: %s", type(exc).__name__)
        return None


async def _lookup(cache: Cache, key: str, case: Case, trial: int) -> CaseOutput | None:
    hit = await asyncio.to_thread(cache.get, key)
    if hit is None:
        return None
    if hit.case_id != case.id or hit.trial != trial:
        log.warning("ignoring cache entry %s recorded for another case or trial", key)
        return None
    return hit


async def _store(cache: Cache, key: str, out: CaseOutput) -> None:
    """A failed cache write must not discard a good output."""
    try:
        await asyncio.to_thread(cache.put, key, out)
    except (OSError, ValueError) as exc:
        log.warning("could not write cache entry %s: %s", key, type(exc).__name__)


async def _one(
    target: Target,
    case: Case,
    trial: int,
    *,
    slots: asyncio.Semaphore,
    cache: Cache | None,
    replay: bool,
    fingerprint: str,
) -> CaseOutput:
    key = _key(fingerprint, case, trial) if cache is not None else None
    if cache is not None and key is not None:
        hit = await _lookup(cache, key, case, trial)
        if hit is not None:
            return hit
    if replay:
        return CaseOutput(case_id=case.id, trial=trial, error=CACHE_MISS)
    out = await _call_target(target, case, trial, slots)
    if cache is not None and key is not None:
        await _store(cache, key, out)
    return out


async def _guarded(
    target: Target,
    case: Case,
    trial: int,
    *,
    slots: asyncio.Semaphore,
    cache: Cache | None,
    replay: bool,
    fingerprint: str,
) -> CaseOutput:
    """``_one``, with any unexpected exception turned into this job's error."""
    try:
        return await _one(
            target, case, trial, slots=slots, cache=cache, replay=replay, fingerprint=fingerprint
        )
    except Exception as exc:
        log.warning("runner failed on a case: %s", type(exc).__name__)
        return CaseOutput(
            case_id=case.id, trial=trial, error=f"runner failed on this case: {type(exc).__name__}"
        )


async def run_suite(
    suite: SuiteConfig,
    cases: list[Case],
    target: Target,
    *,
    trials: int,
    concurrency: int,
    cache: Cache | None,
    replay: bool,
    fingerprint: str = "",
) -> list[CaseOutput]:
    """Outputs ordered by case, then trial. ``replay`` makes no target calls."""
    if trials < 1:
        raise ValueError("trials must be >= 1")
    if concurrency < 1:
        raise ValueError("concurrency must be >= 1")
    if cache is not None and not fingerprint:
        # An empty fingerprint would let two different targets share cache entries.
        raise ValueError("a cache needs a non-empty fingerprint")
    log.info("suite %s: %d cases x %d trials", suite.name, len(cases), trials)
    slots = asyncio.Semaphore(concurrency)
    jobs = [
        _guarded(
            target,
            case,
            trial,
            slots=slots,
            cache=cache,
            replay=replay,
            fingerprint=fingerprint,
        )
        for case in cases
        for trial in range(trials)
    ]
    return list(await asyncio.gather(*jobs))
