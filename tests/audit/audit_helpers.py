"""Shared helpers for the audit tests."""

from __future__ import annotations

from typing import Any

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.protocols import Check


def make_check(**spec: Any) -> Check:
    return build_check(CheckSpec.model_validate(spec))


class EmptyIsSuccess:
    """The tau-bench flaw: a response with nothing in it counts as task success."""

    name = "task_done"
    metric = "task_done"

    def applies(self, case: Case) -> bool:
        return True

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        output = out.output
        passed = not (isinstance(output, dict) and output.get("status") == "failed")
        return CheckResult(
            check=self.name, metric=self.metric, score=1.0 if passed else 0.0, passed=passed
        )
