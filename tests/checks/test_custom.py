from __future__ import annotations

import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckSpec

MODULE = textwrap.dedent(
    """
    from kasauti.models import CheckResult

    def as_bool(case, out):
        return out.output == case.expected

    def as_float(case, out):
        return 0.5

    async def as_async(case, out):
        return CheckResult(check="x", metric="y", score=1.0, passed=True, detail="ok")

    def boom(case, out):
        raise RuntimeError("customer secret in message")

    def wrong_type(case, out):
        return "yes"

    NOT_CALLABLE = 3
    """
)


@pytest.fixture
def custom_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    (tmp_path / "kasauti_test_custom_mod.py").write_text(MODULE, encoding="utf-8", newline="\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "kasauti_test_custom_mod"
    sys.modules.pop("kasauti_test_custom_mod", None)


CASE = Case(id="c1", input={}, expected={"a": 1})
OUT = CaseOutput(case_id="c1", trial=0, output={"a": 1})


async def _score(mod: str, fn: str, **params: object) -> tuple[float, bool, str | None, str]:
    check = build_check(CheckSpec(check="custom", metric="m", function=f"{mod}:{fn}", **params))
    assert check.applies(CASE)
    r = await check.score(CASE, OUT)
    assert r.check == "custom"
    assert r.metric == "m"
    return r.score, r.passed, r.error, r.detail


async def test_custom_return_types(custom_module: str) -> None:
    assert (await _score(custom_module, "as_bool"))[:3] == (1.0, True, None)
    assert (await _score(custom_module, "as_float"))[:2] == (0.5, False)
    assert (await _score(custom_module, "as_float", pass_threshold=0.5))[:2] == (0.5, True)
    score, passed, _, detail = await _score(custom_module, "as_async")
    assert (score, passed, detail) == (1.0, True, "ok")


async def test_custom_failure_is_an_error_result(custom_module: str) -> None:
    score, passed, error, _ = await _score(custom_module, "boom")
    assert (score, passed) == (0.0, False)
    assert error is not None
    assert "RuntimeError" in error
    assert "secret" not in error
    _, _, wrong, _ = await _score(custom_module, "wrong_type")
    assert wrong is not None


def test_custom_bad_function_spec(custom_module: str) -> None:
    with pytest.raises(ValueError, match="module:function"):
        build_check(CheckSpec(check="custom", function="nocolon"))
    with pytest.raises(ValueError, match="import"):
        build_check(CheckSpec(check="custom", function="kasauti_no_such_mod_xyz:f"))
    with pytest.raises(ValueError, match="callable"):
        build_check(CheckSpec(check="custom", function=f"{custom_module}:NOT_CALLABLE"))
    with pytest.raises(ValueError, match="callable"):
        build_check(CheckSpec(check="custom", function=f"{custom_module}:missing"))
