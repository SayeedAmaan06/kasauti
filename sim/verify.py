"""Check the fast path for rule 4 against the real gate: ``compare`` then ``decide``.

Each sample is a random suite: ``m`` gated pass-or-fail metrics over ``n`` cases, each
with its own tolerance, one ``p_threshold``, and tables drawn from the study's own model
(random true drop and discordance) so many samples sit near the decision boundary. The
tables are turned into real ``RunResult`` objects, case by case, with the concordant
cases split between both-pass and both-fail at random, and the verdict's ``fail`` status
is compared with ``sim.shipped.blocks``.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime
from fractions import Fraction

from kasauti.compare import compare
from kasauti.gate import decide
from kasauti.models import (
    CaseOutput,
    CaseScore,
    CheckResult,
    GateSpec,
    MetricGate,
    RunManifest,
    RunResult,
)
from sim import shipped
from sim.sampling import Table, cell_rates, cell_seed, multinomial_table

_STARTED = datetime(2026, 12, 1, tzinfo=UTC)
METRIC_COUNTS = (1, 2, 3, 5, 10, 20)
VERIFY_DROPS = (Fraction(0), Fraction(2, 100), Fraction(5, 100), Fraction(10, 100))
VERIFY_DISCORDANCE = (Fraction(4, 100), Fraction(10, 100), Fraction(20, 100))
VERIFY_MAX_DROPS = (0.0, 0.02, 0.03, 0.05)


@dataclass(frozen=True)
class Sample:
    """One random suite and the gate settings it is judged under."""

    n: int
    tables: tuple[Table, ...]
    max_drops: tuple[float, ...]
    p_threshold: float


@dataclass(frozen=True)
class Outcome:
    fast: bool
    real: bool


def draw_sample(rng: random.Random, n: int, thresholds: tuple[float, ...]) -> Sample:
    m = rng.choice(METRIC_COUNTS)
    tables = tuple(
        multinomial_table(
            rng, n, *cell_rates(rng.choice(VERIFY_DISCORDANCE), rng.choice(VERIFY_DROPS))
        )
        for _ in range(m)
    )
    max_drops = tuple(rng.choice(VERIFY_MAX_DROPS) for _ in range(m))
    return Sample(n=n, tables=tables, max_drops=max_drops, p_threshold=rng.choice(thresholds))


def _manifest() -> RunManifest:
    return RunManifest(
        suite="sim",
        split="dev",
        git_sha="0" * 40,
        cases_hash="sim",
        target_fingerprint="sim",
        kasauti_version="0.1.0",
        seed=0,
        started_at=_STARTED,
    )


def _case_scores(rng: random.Random, n: int, table: Table) -> list[tuple[float, float]]:
    """Per-case (base, head) scores realising ``table`` in a random case order."""
    n10, n01 = table
    rest = n - n10 - n01
    n11 = sum(rng.random() < 0.7 for _ in range(rest))
    pairs = [(1.0, 0.0)] * n10 + [(0.0, 1.0)] * n01 + [(1.0, 1.0)] * n11
    pairs += [(0.0, 0.0)] * (rest - n11)
    rng.shuffle(pairs)
    return pairs


def build_runs(rng: random.Random, sample: Sample) -> tuple[RunResult, RunResult]:
    """Real base and head runs whose metric ``m<i>`` has paired table ``tables[i]``."""
    ids = [f"case{i:03d}" for i in range(sample.n)]
    per_metric = [_case_scores(rng, sample.n, t) for t in sample.tables]
    runs: list[RunResult] = []
    for side in (0, 1):
        scores = [
            CaseScore(
                case_id=cid,
                trial=0,
                tier="quality",
                results=[
                    CheckResult(
                        check=f"m{j}", metric=f"m{j}", score=s[c][side], passed=s[c][side] == 1.0
                    )
                    for j, s in enumerate(per_metric)
                ],
            )
            for c, cid in enumerate(ids)
        ]
        outputs = [CaseOutput(case_id=cid, trial=0, output={"ok": True}) for cid in ids]
        runs.append(RunResult(manifest=_manifest(), outputs=outputs, scores=scores))
    return runs[0], runs[1]


def real_blocks(base: RunResult, head: RunResult, sample: Sample) -> bool:
    gate = GateSpec(
        metrics={f"m{j}": MetricGate(max_drop=md) for j, md in enumerate(sample.max_drops)},
        p_threshold=sample.p_threshold,
    )
    return decide(compare(base, head, gate), gate).status == "fail"


def fast_blocks(sample: Sample) -> bool:
    deltas = {
        (sample.n, n10, n01): shipped.posterior_delta((sample.n, n10, n01))
        for n10, n01 in sample.tables
        if shipped.may_survive(n10, n01, sample.p_threshold)
    }
    return shipped.blocks(sample.n, sample.tables, sample.max_drops, sample.p_threshold, deltas)


def check_one(args: tuple[int, int, int, tuple[float, ...]]) -> Outcome:
    """Draw sample ``index`` for size ``n`` and judge it both ways."""
    master, n, index, thresholds = args
    rng = random.Random(cell_seed(master, f"verify:{n}:{index}"))
    sample = draw_sample(rng, n, thresholds)
    base, head = build_runs(rng, sample)
    return Outcome(fast=fast_blocks(sample), real=real_blocks(base, head, sample))
