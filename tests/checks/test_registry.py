from __future__ import annotations

import pytest

from kasauti.checks.registry import CHECKS, build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.protocols import Check

CORE = {
    "equals",
    "regex",
    "json_schema",
    "number_within",
    "date_equals",
    "items_match",
    "must_not_claim",
    "custom",
    "tool_called",
    "tool_not_called",
    "tool_order",
    "no_write_without_approval",
    "max_steps",
    "text_never_sent",
    "silent_error",
    "brier",
}


def test_registry_has_every_core_check() -> None:
    assert set(CHECKS) == CORE


def test_registry_is_read_only() -> None:
    with pytest.raises(TypeError):
        CHECKS["x"] = CHECKS["equals"]  # type: ignore[index]


def test_built_checks_implement_protocol() -> None:
    check = build_check(CheckSpec(check="equals", field="a", metric="acc"))
    assert isinstance(check, Check)
    assert check.name == "equals"
    assert check.metric == "acc"


def test_unknown_name_suggests_nearest() -> None:
    with pytest.raises(ValueError, match="'equals'"):
        build_check(CheckSpec(check="equal"))
    with pytest.raises(ValueError, match="valid"):
        build_check(CheckSpec(check="zzzzzz"))


class PackCheck:
    name = "gstin_valid"

    def __init__(self, spec: CheckSpec) -> None:
        self.metric = spec.metric_name

    def applies(self, case: Case) -> bool:
        return True

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        return CheckResult(check=self.name, metric=self.metric, score=1.0, passed=True)


def test_extra_checks_from_packs() -> None:
    check = build_check(CheckSpec(check="gstin_valid"), extra={"gstin_valid": PackCheck})
    assert isinstance(check, PackCheck)
    with pytest.raises(ValueError, match="gstin_valid"):
        build_check(CheckSpec(check="gstin_vald"), extra={"gstin_valid": PackCheck})


def test_extra_may_not_shadow_core() -> None:
    with pytest.raises(ValueError, match="shadow"):
        build_check(CheckSpec(check="equals"), extra={"equals": PackCheck})
