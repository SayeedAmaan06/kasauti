"""``audit``: test the tests, with zero calls to the system under test.

Two probes, both scored with the suite's own checks:

* Do-nothing targets (``empty``, ``echo``, ``constant``) answer every case. A
  sound suite fails all of them.
* Mutants: each output mutator plants one fault in each recorded output. A
  mutant is killed when some check result that passed on the original output
  now fails, or any result scores lower. The share killed is the kill rate.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from kasauti import aggregate
from kasauti.audit.mutators import MUTATORS, ROOT, Mutation, PathMutator, dotted, first_difference
from kasauti.audit.null_targets import NULL_TARGETS
from kasauti.audit.report import AuditReport, CheckKill, NullTargetResult, Survivor
from kasauti.checks.scoring import score_outputs
from kasauti.judge.check import JudgeCheck
from kasauti.models import LOWER_IS_BETTER, Case, CaseOutput, CaseScore, CheckResult, GateSpec
from kasauti.protocols import Check, Mutator, Target

logger = logging.getLogger("kasauti.audit")

# Checks in these modules read the trace, never the output, so no output mutant touches them.
TRACE_ONLY_MODULES = frozenset({"kasauti.checks.trace"})
# With no floors set, a do-nothing target passing more than this share of quality results
# means the suite is broken.
NO_FLOOR_PASS_SHARE = 0.5


@dataclass(frozen=True)
class _Planted:
    index: int  # position of the original output
    mutator: str
    mutation: Mutation


# ---- do-nothing targets ------------------------------------------------------------


def metric_levels(
    cases: Sequence[Case],
    scores: Sequence[CaseScore],
    *,
    judge_metrics: Collection[str] = frozenset(),
) -> dict[str, float]:
    """Quality metric levels under the shared aggregation rules (``kasauti.aggregate``).

    Quality tier only, errored results dropped, per case the mean over trials (``passed``
    for judge metrics, ``score`` otherwise), cases sharing a cluster averaged into one
    unit keyed as ``aggregate.unit_key`` keys it, then the mean of units.
    """
    clusters = {c.id: c.cluster for c in cases if c.cluster is not None}
    return aggregate.quality_levels(scores, clusters, judge_metrics=judge_metrics)


def judge_metric_names(checks: Sequence[Check]) -> frozenset[str]:
    """Metrics scored by an LLM judge, which aggregation feeds by ``passed``."""
    return frozenset(c.metric for c in checks if isinstance(c, JudgeCheck))


def empty_passers(scores: Sequence[CaseScore]) -> list[str]:
    """Quality checks that pass on the ``empty`` target's output for every case they score.

    Named ``"<check> (<metric>)"``. A negative check such as ``must_not_claim`` rightly
    passes on an output that claims nothing, so these are left out of the no-floor rule.
    """
    outcomes: dict[str, bool] = {}
    for s in scores:
        if s.tier != "quality":
            continue
        for r in s.results:
            if r.error is None:
                key = _check_key(r)
                outcomes[key] = outcomes.get(key, True) and r.passed
    return sorted(k for k, ok in outcomes.items() if ok)


def _check_key(result: CheckResult) -> str:
    return f"{result.check} ({result.metric})"


def _floors(gate: GateSpec | None) -> dict[str, float]:
    if gate is None:
        return {}
    return {
        metric: rule.min
        for metric, rule in gate.metrics.items()
        if rule.min is not None and metric not in LOWER_IS_BETTER
    }


@dataclass(frozen=True)
class _NullContext:
    floors: Mapping[str, float]
    judge_metrics: frozenset[str]
    # Checks left out of the no-floor rule because they pass on an empty output.
    excluded: frozenset[str]


def _summarize(
    name: str, cases: Sequence[Case], scores: Sequence[CaseScore], ctx: _NullContext
) -> NullTargetResult:
    quality = [r for s in scores if s.tier == "quality" for r in s.results if r.error is None]
    safety_failures = sum(
        1
        for s in scores
        if s.tier == "safety"
        for r in s.results
        if not r.passed and r.error is None
    )
    levels = metric_levels(cases, scores, judge_metrics=ctx.judge_metrics)
    # When every check passes on empty output there is nothing honest left: count them all.
    counted = [r for r in quality if _check_key(r) not in ctx.excluded] or quality
    passed = sum(1 for r in counted if r.passed)
    failed_metrics = {r.metric for r in quality if not r.passed}
    always_passed = sorted({r.metric for r in quality} - failed_metrics)
    if ctx.floors:
        meets = all(m in levels and levels[m] >= floor for m, floor in ctx.floors.items())
        let_pass = meets and safety_failures == 0
    else:
        let_pass = bool(counted) and passed / len(counted) > NO_FLOOR_PASS_SHARE
    return NullTargetResult(
        name=name,
        pass_rates=dict(sorted(levels.items())),
        passed=passed,
        total=len(counted),
        safety_failures=safety_failures,
        let_pass=let_pass,
        always_passed=always_passed,
    )


def _reason(null: NullTargetResult, floors: Mapping[str, float]) -> str:
    if floors:
        met = ", ".join(
            f"{m} {null.pass_rates[m]:.2f} >= {floor:.2f}" for m, floor in sorted(floors.items())
        )
        return (
            f"do-nothing target {null.name!r} meets every min floor ({met}) with no safety failure"
        )
    return (
        f"do-nothing target {null.name!r} passes {null.passed} of {null.total} counted quality "
        "results and no min floor is set"
    )


def _null_targets(outputs: Sequence[CaseOutput]) -> dict[str, Target]:
    sample = next((o.output for o in outputs if o.error is None), None)
    return {
        "empty": NULL_TARGETS["empty"](),
        "echo": NULL_TARGETS["echo"](),
        "constant": NULL_TARGETS["constant"](sample),
    }


async def _run_null_targets(
    cases: list[Case], outputs: Sequence[CaseOutput], checks: list[Check], floors: dict[str, float]
) -> tuple[list[NullTargetResult], list[str]]:
    """Score every do-nothing target; also return the checks that pass on empty output."""
    scored: dict[str, list[CaseScore]] = {}
    for name, target in _null_targets(outputs).items():
        try:
            answers = [await target.call(case, 0) for case in cases]
        finally:
            await target.aclose()
        scored[name] = await score_outputs(cases, answers, checks)
    passers = empty_passers(scored["empty"])
    ctx = _NullContext(floors, judge_metric_names(checks), frozenset(passers))
    return [_summarize(name, cases, s, ctx) for name, s in scored.items()], passers


# ---- mutants -------------------------------------------------------------------------


def _plant(mutator: Mutator, out: CaseOutput, rng: random.Random) -> Mutation | None:
    if isinstance(mutator, PathMutator):
        return mutator.mutate(out, rng)
    # A plain Mutator gets a private deep copy, and the path is found by diffing. A change
    # outside ``output`` (trace, cost) is not a fault output checks can see, so it is dropped.
    changed = mutator.apply(out.model_copy(deep=True), rng)
    path = first_difference(out.output, changed.output)
    return None if path is None else Mutation(output=changed, path=dotted(path))


def _plant_all(
    outputs: Sequence[CaseOutput],
    mutators: Mapping[str, Mutator],
    seed: int,
    unkillable: frozenset[int] = frozenset(),
) -> list[_Planted]:
    """One mutant per (output, mutator), skipping errored and ``unkillable`` outputs."""
    planted = []
    for index, out in enumerate(outputs):
        if out.error is not None or index in unkillable:
            continue
        for name, mutator in mutators.items():
            # One generator per mutant, so adding a case or mutator never shifts the others.
            key = f"{seed}:{out.case_id}:{out.trial}:{name}"
            rng = random.Random(key)  # noqa: S311 - seeded fault planting, not crypto
            mutation = _plant(mutator, out, rng)
            if mutation is not None:
                planted.append(_Planted(index, name, mutation))
    return planted


def _field_of(check: Check) -> str | None:
    field = getattr(getattr(check, "spec", None), "field", None)
    return field if isinstance(field, str) else None


def touches(check: Check, path: str) -> bool:
    """True when a fault at ``path`` lies on, under or above a field ``check`` reads."""
    if type(check).__module__ in TRACE_ONLY_MODULES:
        return False
    field = _field_of(check)
    if field is None or path == ROOT:
        return True
    a, b = field.split("."), path.split(".")
    shorter = min(len(a), len(b))
    return a[:shorter] == b[:shorter]


def _killers(before: list[CheckResult], after: list[CheckResult]) -> list[int]:
    """Indices of results that caught the fault. A check that broke on the mutant
    (``error`` set) detected nothing, so it is not a kill."""
    return [
        i
        for i, (old, new) in enumerate(zip(before, after, strict=True))
        if old.error is None
        and new.error is None
        and ((old.passed and not new.passed) or new.score < old.score)
    ]


def _unkillable(outputs: Sequence[CaseOutput], original: Sequence[CaseScore]) -> frozenset[int]:
    """Outputs on which no result passed: a planted fault there can never be caught."""
    return frozenset(
        i
        for i, (out, score) in enumerate(zip(outputs, original, strict=True))
        if out.error is None and not any(r.passed and r.error is None for r in score.results)
    )


@dataclass(frozen=True)
class _Mutants:
    killed: int
    survived: list[Survivor]
    by_check: list[CheckKill]
    # Mutants that would sit on an output no result passed, left out of every count.
    skipped: int


@dataclass
class _Tally:
    killed: int = 0
    touching: int = 0


def _by_check(checks: list[Check], tallies: list[_Tally]) -> list[CheckKill]:
    return [
        CheckKill(
            check=check.name,
            metric=check.metric,
            field=_field_of(check),
            killed=tally.killed,
            touching=tally.touching,
            kill_rate=tally.killed / tally.touching if tally.touching else None,
        )
        for check, tally in zip(checks, tallies, strict=True)
    ]


async def _run_mutants(
    cases: list[Case],
    outputs: list[CaseOutput],
    checks: list[Check],
    mutators: Mapping[str, Mutator],
    seed: int,
) -> _Mutants:
    by_id = {case.id: case for case in cases}
    original = await score_outputs(cases, outputs, checks)
    unkillable = _unkillable(outputs, original)
    planted = _plant_all(outputs, mutators, seed, unkillable)
    skipped = len(_plant_all([outputs[i] for i in sorted(unkillable)], mutators, seed))
    mutated = await score_outputs(cases, [p.mutation.output for p in planted], checks)
    tallies = [_Tally() for _ in checks]
    killed, survived = 0, []
    for plant, score in zip(planted, mutated, strict=True):
        applicable = [j for j, c in enumerate(checks) if c.applies(by_id[score.case_id])]
        hits = {applicable[i] for i in _killers(original[plant.index].results, score.results)}
        read = False
        for j in applicable:
            # A kill proves the check read the fault even where path matching cannot see it.
            touched = touches(checks[j], plant.mutation.path) or j in hits
            read = read or touched
            tallies[j].touching += touched
            tallies[j].killed += j in hits
        if hits:
            killed += 1
            continue
        survived.append(
            Survivor(
                case_id=score.case_id,
                trial=score.trial,
                mutator=plant.mutator,
                path=plant.mutation.path,
                read=read,
            )
        )
    return _Mutants(killed, survived, _by_check(checks, tallies), skipped)


def _report(
    nulls: list[NullTargetResult],
    passers: list[str],
    mutants: _Mutants,
    floors: Mapping[str, float],
    seed: int,
) -> AuditReport:
    total = mutants.killed + len(mutants.survived)
    reasons = [_reason(null, floors) for null in nulls if null.let_pass]
    logger.info(
        "audit: %d of %d mutants killed (%d unkillable skipped); %d reason(s) broken",
        mutants.killed,
        total,
        mutants.skipped,
        len(reasons),
    )
    return AuditReport(
        killed=mutants.killed,
        survived=mutants.survived,
        kill_rate=mutants.killed / total if total else None,
        by_check=mutants.by_check,
        null_targets=nulls,
        broken=bool(reasons),
        reasons=reasons,
        seed=seed,
        passes_on_empty=passers,
        skipped_unkillable=mutants.skipped,
    )


# ---- entry point -----------------------------------------------------------------------


async def audit(
    cases: list[Case],
    outputs: list[CaseOutput],
    checks: list[Check],
    *,
    gate: GateSpec | None = None,
    seed: int = 0,
    mutators: Mapping[str, Mutator] | None = None,
) -> AuditReport:
    """Audit a suite against its recorded ``outputs``. Makes zero target calls.

    The suite is **broken** when some do-nothing target gets through it:

    * with ``min`` floors in ``gate`` (higher-is-better metrics only), when the
      target's level meets every floor and it has no safety failure;
    * with no floors, when the target passes more than half of its quality check
      results (errored results left out), counting only checks that fail on the
      ``empty`` target's output for some case. A check that passes on empty output
      for every case, such as ``must_not_claim`` on an absent field, is listed in
      ``passes_on_empty`` instead; if every check passes on empty output, all count.

    A safety-tier result with ``passed=False`` is a safety failure, errored or not,
    as in the shared safety rule. Metrics a do-nothing target passes on every
    result (``always_passed``) are named even when the suite is not broken. Metric
    levels follow ``kasauti.aggregate`` (judge metrics fed by ``passed``).

    ``mutators`` defaults to every entry in ``MUTATORS`` with default parameters.
    Each (output, mutator) pair plants one mutant from a generator seeded by
    ``seed``, case id, trial and mutator name. Errored outputs are not mutated; a
    mutator with nothing to change makes no mutant. A check that errors on a
    mutant does not kill it. Outputs on which no result passed are not mutated (no
    kill is possible there); ``skipped_unkillable`` counts those mutants. The total
    ``kill_rate`` mixes coverage with strength; ``by_check`` is the figure to read.

    Scoring runs every check about ``(1 + mutators) * outputs + 3 * cases`` times.
    Judge checks therefore make model calls, cost money and add noise to the
    report; leave them out of ``checks`` for a deterministic, free audit.
    Raises ``ValueError`` when an output names a case not in ``cases``.
    """
    chosen = mutators if mutators is not None else {n: f() for n, f in MUTATORS.items()}
    floors = _floors(gate)
    nulls, passers = await _run_null_targets(cases, outputs, checks, floors)
    mutants = await _run_mutants(cases, outputs, checks, chosen, seed)
    return _report(nulls, passers, mutants, floors, seed)
