from __future__ import annotations

from kasauti.audit.null_targets import NULL_TARGETS, ConstantTarget, EchoTarget, EmptyTarget
from kasauti.models import Case
from kasauti.protocols import Target

CASE = Case(id="c1", input={"text": "hello", "n": 3})


async def test_empty_returns_an_empty_object() -> None:
    out = await EmptyTarget().call(CASE, 2)
    assert out.output == {}
    assert (out.case_id, out.trial, out.error) == ("c1", 2, None)


async def test_echo_returns_the_input_as_a_copy() -> None:
    out = await EchoTarget().call(CASE, 0)
    assert out.output == CASE.input
    assert out.output is not CASE.input


async def test_constant_returns_the_same_value_for_every_case() -> None:
    target = ConstantTarget(value={"answer": 7})
    first = await target.call(CASE, 0)
    second = await target.call(Case(id="c2", input={}), 0)
    assert first.output == second.output == {"answer": 7}
    first.output["answer"] = 8
    assert (await target.call(CASE, 0)).output == {"answer": 7}


async def test_registry_builds_targets_that_satisfy_the_protocol() -> None:
    assert set(NULL_TARGETS) == {"empty", "echo", "constant"}
    for factory in NULL_TARGETS.values():
        target = factory()
        assert isinstance(target, Target)
        await target.aclose()
