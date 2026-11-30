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


def _write_module(root: Path, name: str, body: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8", newline="\n")


async def test_custom_loads_from_root_without_sys_path(tmp_path: Path) -> None:
    # Two projects with a module of the same name must not share it.
    _write_module(tmp_path / "a", "kasauti_root_mod", "def f(case, out):\n    return 1.0\n")
    _write_module(tmp_path / "b", "kasauti_root_mod", "def f(case, out):\n    return 0.25\n")
    path_before = list(sys.path)
    spec = CheckSpec(check="custom", function="kasauti_root_mod:f")
    check_a = build_check(spec, root=tmp_path / "a")
    check_b = build_check(spec, root=tmp_path / "b")
    assert (await check_a.score(CASE, OUT)).score == 1.0
    assert (await check_b.score(CASE, OUT)).score == 0.25
    assert sys.path == path_before
    assert "kasauti_root_mod" not in sys.modules


def test_custom_root_shares_one_module_per_file(tmp_path: Path) -> None:
    _write_module(tmp_path, "kasauti_once_mod", "LOADS = []\nLOADS.append(1)\nf = len\n")
    first = build_check(CheckSpec(check="custom", function="kasauti_once_mod:f"), root=tmp_path)
    second = build_check(CheckSpec(check="custom", function="kasauti_once_mod:f"), root=tmp_path)
    assert first.function is second.function  # type: ignore[attr-defined]


def test_custom_root_loads_a_dotted_module(tmp_path: Path) -> None:
    _write_module(tmp_path / "pkg", "__init__", "")
    _write_module(tmp_path / "pkg", "checks", "def f(case, out):\n    return True\n")
    build_check(CheckSpec(check="custom", function="pkg.checks:f"), root=tmp_path)


def test_custom_root_errors_hide_the_import_message(tmp_path: Path) -> None:
    _write_module(tmp_path, "kasauti_bad_mod", "raise RuntimeError('customer secret')\n")
    with pytest.raises(ValueError, match="RuntimeError") as info:
        build_check(CheckSpec(check="custom", function="kasauti_bad_mod:f"), root=tmp_path)
    assert "secret" not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__
    with pytest.raises(ValueError, match="cannot find"):
        build_check(CheckSpec(check="custom", function="absent_mod:f"), root=tmp_path)
    with pytest.raises(ValueError, match="module:function"):
        build_check(CheckSpec(check="custom", function="../evil:f"), root=tmp_path)


def test_custom_without_root_hides_the_import_message(custom_module: str) -> None:
    with pytest.raises(ValueError, match="import") as info:
        build_check(CheckSpec(check="custom", function="kasauti_no_such_mod_xyz:f"))
    assert info.value.__suppress_context__


def test_custom_bad_function_spec(custom_module: str) -> None:
    with pytest.raises(ValueError, match="module:function"):
        build_check(CheckSpec(check="custom", function="nocolon"))
    with pytest.raises(ValueError, match="import"):
        build_check(CheckSpec(check="custom", function="kasauti_no_such_mod_xyz:f"))
    with pytest.raises(ValueError, match="callable"):
        build_check(CheckSpec(check="custom", function=f"{custom_module}:NOT_CALLABLE"))
    with pytest.raises(ValueError, match="callable"):
        build_check(CheckSpec(check="custom", function=f"{custom_module}:missing"))
