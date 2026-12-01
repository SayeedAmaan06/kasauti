"""Score target outputs with a suite's checks."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import TYPE_CHECKING

from kasauti.models import Case, CaseOutput, CaseScore, CheckResult
from kasauti.protocols import Check

if TYPE_CHECKING:
    import asyncio

logger = logging.getLogger("kasauti.checks")

# Most scores in flight at once. Judge checks make HTTP calls, so fan-out is capped.
MAX_CONCURRENT_SCORES = 16


async def _safe_score(
    check: Check, case: Case, out: CaseOutput, limit: asyncio.Semaphore
) -> CheckResult:
    """Run one check, turning an exception from a non-core check into an error result."""
    async with limit:
        try:
            return await check.score(case, out)
        except Exception as exc:
            # Only the type: exception text may quote case data.
            logger.warning("check %s raised %s", check.name, type(exc).__name__)
            return CheckResult(
                check=check.name,
                metric=check.metric,
                score=0.0,
                passed=False,
                error=f"check raised {type(exc).__name__}",
            )


def _applies(check: Check, case: Case) -> bool | CheckResult:
    """``check.applies(case)``, or an error result when ``applies`` itself raises."""
    try:
        return bool(check.applies(case))
    except Exception as exc:
        logger.warning("check %s applies() raised %s", check.name, type(exc).__name__)
        return CheckResult(
            check=check.name,
            metric=check.metric,
            score=0.0,
            passed=False,
            error=f"applies raised {type(exc).__name__}",
        )


def applicable_checks(case: Case, checks: list[Check]) -> list[Check]:
    """The checks that produce a ``CheckResult`` for ``case``, in order.

    A check whose ``applies`` raises is included: scoring reports it as an
    error for this case, so the case is not unchecked.
    """
    return [c for c in checks if _applies(c, case) is not False]


async def _ready(result: CheckResult) -> CheckResult:
    return result


async def _score_one(
    case: Case, out: CaseOutput, checks: list[Check], limit: asyncio.Semaphore
) -> CaseScore:
    import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

    if out.error is not None:
        return CaseScore(case_id=out.case_id, trial=out.trial, tier=case.tier, results=[])
    pending: list[Awaitable[CheckResult]] = []
    for check in checks:
        verdict = _applies(check, case)
        if isinstance(verdict, CheckResult):
            pending.append(_ready(verdict))
        elif verdict:
            pending.append(_safe_score(check, case, out, limit))
    results = await asyncio.gather(*pending)
    return CaseScore(case_id=out.case_id, trial=out.trial, tier=case.tier, results=list(results))


async def score_outputs(
    cases: list[Case], outputs: list[CaseOutput], checks: list[Check]
) -> list[CaseScore]:
    """One ``CaseScore`` per output, in output order.

    An errored output gets ``results == []``. Only checks that apply to the case run.
    Raises ``ValueError`` when an output names a case not in ``cases``.
    """
    import asyncio  # noqa: PLC0415 - asyncio stays off the CLI start-up path

    by_id = {case.id: case for case in cases}
    missing = sorted({o.case_id for o in outputs if o.case_id not in by_id})
    if missing:
        raise ValueError(f"outputs for unknown case id(s): {', '.join(missing)}")
    limit = asyncio.Semaphore(MAX_CONCURRENT_SCORES)
    scored = await asyncio.gather(
        *(_score_one(by_id[o.case_id], o, checks, limit) for o in outputs)
    )
    return list(scored)
