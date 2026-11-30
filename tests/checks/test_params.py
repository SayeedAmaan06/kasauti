from __future__ import annotations

from typing import Any

import pytest

from kasauti.checks.base import BaseCheck
from kasauti.checks.registry import CHECKS, build_check
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec


def _build(**keys: Any) -> object:
    return build_check(CheckSpec.model_validate(keys))


@pytest.mark.parametrize(
    ("typo", "nearest"),
    [("feild", "field"), ("tag", "tags"), ("metrics", "metric"), ("fields", "field")],
)
def test_near_miss_of_a_top_level_key_is_rejected(typo: str, nearest: str) -> None:
    with pytest.raises(ValueError, match=rf"{typo!r}.*did you mean {nearest!r}"):
        _build(check="equals", **{typo: "x"})


def test_unknown_param_names_the_nearest_valid_param() -> None:
    with pytest.raises(ValueError, match=r"'tolerence'.*did you mean 'tolerance'"):
        _build(check="number_within", field="t", tolerence=1)


def test_unknown_param_with_no_near_match_lists_the_accepted_ones() -> None:
    with pytest.raises(ValueError, match=r"'zzzz'.*accepted"):
        _build(check="regex", pattern="a", zzzz=1)


def test_declared_params_are_accepted() -> None:
    _build(check="items_match", field="items", key="sku", fields=["qty"], threshold=0.9)
    _build(check="equals", field="a", value=3)
    _build(check="must_not_claim", patterns=["x"], ignore_case=True)


def test_missing_required_param_is_named() -> None:
    with pytest.raises(ValueError, match="'function'"):
        _build(check="custom")


@pytest.mark.parametrize("name", sorted(CHECKS))
def test_every_core_check_rejects_an_unknown_param(name: str) -> None:
    cls = CHECKS[name]
    assert issubclass(cls, BaseCheck)
    assert not cls.required_params & cls.optional_params
    with pytest.raises(ValueError, match=rf"{name}: unknown param 'zz_unknown'"):
        _build(check=name, field="a", zz_unknown=1)


class UndeclaredPackCheck:
    name = "pack_thing"

    def __init__(self, spec: CheckSpec) -> None:
        self.metric = spec.metric_name

    def applies(self, case: Case) -> bool:
        return True

    async def score(self, case: Case, out: CaseOutput) -> CheckResult:
        return CheckResult(check=self.name, metric=self.metric, score=1.0, passed=True)


def test_extra_checks_still_reject_top_level_near_misses() -> None:
    extra = {"pack_thing": UndeclaredPackCheck}
    build_check(CheckSpec(check="pack_thing", threshold=1), extra=extra)
    with pytest.raises(ValueError, match="did you mean 'field'"):
        build_check(CheckSpec.model_validate({"check": "pack_thing", "feild": "a"}), extra=extra)


class NotACheck:
    def __init__(self, spec: CheckSpec) -> None:
        self.spec = spec


def test_extra_that_does_not_build_a_check_is_rejected() -> None:
    with pytest.raises(TypeError, match="not_a_check"):
        build_check(CheckSpec(check="not_a_check"), extra={"not_a_check": NotACheck})  # type: ignore[dict-item]


class DeclaredPackCheck(UndeclaredPackCheck):
    required_params = frozenset({"rubric"})
    optional_params = frozenset({"threshold"})


def test_extra_checks_that_declare_params_are_validated() -> None:
    extra = {"pack_thing": DeclaredPackCheck}
    build_check(CheckSpec(check="pack_thing", rubric="r.yaml"), extra=extra)
    with pytest.raises(ValueError, match="did you mean 'threshold'"):
        build_check(CheckSpec(check="pack_thing", rubric="r", treshold=1), extra=extra)
    with pytest.raises(ValueError, match="'rubric'"):
        build_check(CheckSpec(check="pack_thing"), extra=extra)
