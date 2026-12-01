"""The fast path for the shipped rule gives the real gate's decision."""

from __future__ import annotations

import random

import pytest
from sim.grid import MASTER_SEED

from kasauti.compare import compare
from kasauti.models import GateSpec, MetricGate
from kasauti.stats.paired import paired_binary
from sim import shipped, verify

THRESHOLDS = (0.9, 0.95, 0.97, 0.99)


@pytest.mark.parametrize("n", [30, 50, 100])
def test_fast_path_agrees_on_a_seeded_sample(n: int) -> None:
    outcomes = [verify.check_one((MASTER_SEED, n, i, THRESHOLDS)) for i in range(15)]
    assert all(o.fast == o.real for o in outcomes)


def _boundary_sample(n: int) -> verify.Sample:
    """A table whose p_worse is just past 0.95 and whose delta sits at a tolerance."""
    for n01 in range(5):
        for n10 in range(n01, n):
            if shipped.p_worse(n10, n01) >= 0.95:
                delta = shipped.raw_delta(n, n10, n01)
                return verify.Sample(n, ((n10, n01),), (-delta,), 0.95)
    raise AssertionError("no boundary table")


@pytest.mark.parametrize("n", [30, 100])
def test_fast_path_agrees_at_the_boundary(n: int) -> None:
    sample = _boundary_sample(n)
    for md in (0.0, sample.max_drops[0], sample.max_drops[0] + 0.01):
        s = verify.Sample(n, sample.tables, (md,), 0.95)
        base, head = verify.build_runs(random.Random(0), s)
        assert verify.fast_blocks(s) == verify.real_blocks(base, head, s)


def test_delta_is_the_raw_paired_difference_compare_reports() -> None:
    assert shipped.raw_delta(50, 6, 4) == -2 / 50
    sample = verify.Sample(40, ((8, 0),), (0.0,), 0.95)
    base, head = verify.build_runs(random.Random(3), sample)
    gate = GateSpec(metrics={"m0": MetricGate(max_drop=0.0)})
    reported = next(d for d in compare(base, head, gate).deltas if d.metric == "m0")
    assert reported.delta == shipped.raw_delta(40, 8, 0) == -0.2
    # The posterior median, which the gate used to read, is shrunk toward zero.
    assert paired_binary(32, 8, 0, 0).delta > -0.2


@pytest.mark.parametrize("n", [30, 40, 100])
def test_fast_path_agrees_with_a_tolerance_equal_to_the_raw_drop(n: int) -> None:
    # delta == -max_drop exactly must pass on both paths (strict "<"), one unit more fails.
    k = 8
    for tables, md in ((((k, 0),), k / n), (((k + 1, 0),), k / n)):
        s = verify.Sample(n, tables, (md,), 0.95)
        base, head = verify.build_runs(random.Random(0), s)
        assert verify.fast_blocks(s) == verify.real_blocks(base, head, s)


def test_built_runs_realise_the_tables() -> None:
    sample = verify.Sample(30, ((4, 1), (0, 2)), (0.0, 0.0), 0.95)
    base, head = verify.build_runs(random.Random(1), sample)
    for j, (n10, n01) in enumerate(sample.tables):
        b = {s.case_id: s.results[j].score for s in base.scores}
        h = {s.case_id: s.results[j].score for s in head.scores}
        assert sum(b[c] == 1.0 and h[c] == 0.0 for c in b) == n10
        assert sum(b[c] == 0.0 and h[c] == 1.0 for c in b) == n01
