"""run_suite: order, concurrency cap, cache and replay."""

from __future__ import annotations

import asyncio
import random
import threading
from pathlib import Path

import pytest

from kasauti.cache import Cache, cache_key
from kasauti.models import Case, CaseOutput, SuiteConfig, TargetSpec
from kasauti.runner import run_suite

SUITE = SuiteConfig(name="s", target=TargetSpec(type="command", run="x"), cases="c.jsonl")
CASES = [Case(id=f"c{i}", input={"i": i}) for i in range(12)]


class FakeTarget:
    def __init__(self, *, fail_ids: frozenset[str] = frozenset(), seed: int = 0) -> None:
        self.calls = 0
        self.in_flight = 0
        self.max_in_flight = 0
        self.fail_ids = fail_ids
        self.rng = random.Random(seed)

    async def call(self, case: Case, trial: int) -> CaseOutput:
        self.calls += 1
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.rng.random() * 0.02)
        finally:
            self.in_flight -= 1
        if case.id in self.fail_ids:
            return CaseOutput(case_id=case.id, trial=trial, error="down")
        return CaseOutput(case_id=case.id, trial=trial, output={"i": case.input["i"], "t": trial})

    async def aclose(self) -> None:
        return None


async def _run(target: object, **kw: object) -> list[CaseOutput]:
    args: dict[str, object] = {"trials": 1, "concurrency": 4, "cache": None, "replay": False}
    args.update(kw)
    return await run_suite(SUITE, CASES, target, **args)  # type: ignore[arg-type]


async def test_order_is_case_then_trial() -> None:
    outs = await _run(FakeTarget(), trials=3)
    assert [(o.case_id, o.trial) for o in outs] == [(c.id, t) for c in CASES for t in range(3)]


@pytest.mark.parametrize("cap", [1, 3])
async def test_in_flight_calls_never_exceed_concurrency(cap: int) -> None:
    target = FakeTarget()
    await _run(target, trials=2, concurrency=cap)
    assert target.calls == 24
    assert target.max_in_flight == cap


async def test_replay_makes_no_calls_and_flags_misses(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    cache.put(cache_key("fp", CASES[0], 0), CaseOutput(case_id="c0", trial=0, output=7))
    target = FakeTarget()
    outs = await _run(target, cache=cache, replay=True, fingerprint="fp")
    assert target.calls == 0
    assert outs[0].output == 7
    assert outs[0].cached is True
    assert all(o.error == "cache miss" and o.output is None for o in outs[1:])


async def test_replay_without_cache_is_all_misses() -> None:
    target = FakeTarget()
    outs = await _run(target, replay=True)
    assert target.calls == 0
    assert {o.error for o in outs} == {"cache miss"}


async def test_cache_hits_skip_calls_and_errors_are_not_cached(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    first = FakeTarget(fail_ids=frozenset({"c3"}))
    await _run(first, cache=cache, fingerprint="fp")
    assert first.calls == 12
    second = FakeTarget()
    outs = await _run(second, cache=cache, fingerprint="fp")
    assert second.calls == 1  # only the errored case is retried
    assert sum(o.cached for o in outs) == 11
    assert outs[3].error is None


async def test_raising_target_becomes_error() -> None:
    class Raising(FakeTarget):
        async def call(self, case: Case, trial: int) -> CaseOutput:
            raise RuntimeError("secret detail")

    outs = await _run(Raising())
    assert all(o.error == "target raised RuntimeError" for o in outs)


async def test_custom_target_envelope_is_unwrapped() -> None:
    class Wrapped(FakeTarget):
        async def call(self, case: Case, trial: int) -> CaseOutput:
            return CaseOutput(
                case_id=case.id, trial=trial, output={"v": 1, "_kasauti": {"cost_usd": 0.5}}
            )

    outs = await _run(Wrapped())
    assert outs[0].output == {"v": 1}
    assert outs[0].cost_usd == 0.5


async def test_cache_hit_recorded_for_another_trial_is_ignored(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    cache.put(cache_key("fp", CASES[0], 0), CaseOutput(case_id="c0", trial=1, output="stale"))
    target = FakeTarget()
    outs = await run_suite(
        SUITE,
        CASES[:1],
        target,
        trials=1,
        concurrency=1,
        cache=cache,
        replay=False,
        fingerprint="fp",
    )
    assert target.calls == 1
    assert outs[0].output == {"i": 0, "t": 0}
    assert outs[0].cached is False


async def test_envelope_survives_a_cache_round_trip(tmp_path: Path) -> None:
    class Wrapped(FakeTarget):
        async def call(self, case: Case, trial: int) -> CaseOutput:
            self.calls += 1
            envelope = {"trace": [{"kind": "tool_call", "name": "lookup"}], "cost_usd": 0.25}
            return CaseOutput(case_id=case.id, trial=trial, output={"v": 1, "_kasauti": envelope})

    cache = Cache(tmp_path)
    first = await run_suite(
        SUITE,
        CASES[:1],
        Wrapped(),
        trials=1,
        concurrency=1,
        cache=cache,
        replay=False,
        fingerprint="fp",
    )
    replayed = await run_suite(
        SUITE,
        CASES[:1],
        Wrapped(),
        trials=1,
        concurrency=1,
        cache=cache,
        replay=True,
        fingerprint="fp",
    )
    for out in (first[0], replayed[0]):
        assert out.output == {"v": 1}
        assert out.cost_usd == 0.25
        assert [e.name for e in out.trace] == ["lookup"]
    assert replayed[0].cached is True


async def test_one_broken_job_does_not_lose_the_others(tmp_path: Path) -> None:
    bad_key = cache_key("fp", CASES[2], 0)

    class Flaky(Cache):
        def get(self, key: str) -> CaseOutput | None:
            if key == bad_key:
                raise RuntimeError("secret detail")
            return super().get(key)

    outs = await _run(FakeTarget(), cache=Flaky(tmp_path), fingerprint="fp")
    assert len(outs) == len(CASES)
    assert outs[2].error == "runner failed on this case: RuntimeError"
    assert outs[2].output is None
    assert all(o.error is None for i, o in enumerate(outs) if i != 2)


async def test_cache_io_runs_off_the_event_loop(tmp_path: Path) -> None:
    loop_thread = threading.get_ident()
    seen: list[int] = []

    class Spy(Cache):
        def get(self, key: str) -> CaseOutput | None:
            seen.append(threading.get_ident())
            return super().get(key)

        def put(self, key: str, out: CaseOutput) -> None:
            seen.append(threading.get_ident())
            super().put(key, out)

    await _run(FakeTarget(), cache=Spy(tmp_path), fingerprint="fp")
    assert seen
    assert loop_thread not in seen


async def test_rejects_bad_arguments() -> None:
    with pytest.raises(ValueError, match="concurrency"):
        await _run(FakeTarget(), concurrency=0)
    with pytest.raises(ValueError, match="trials"):
        await _run(FakeTarget(), trials=0)
