from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec

ScoreFn = Callable[[dict[str, Any], Case, CaseOutput], Awaitable[CheckResult]]


@pytest.fixture
def run_check() -> ScoreFn:
    """Build a check from spec keys and score one case/output pair."""

    async def _run(spec: dict[str, Any], case: Case, out: CaseOutput) -> CheckResult:
        check = build_check(CheckSpec.model_validate(spec))
        assert check.applies(case)
        return await check.score(case, out)

    return _run
