"""Render ``results.md`` from the study's JSON document."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sim import findings, tables
from sim.analysis import mc_se
from sim.grid import CURRENT_THRESHOLD


@dataclass(frozen=True)
class Header:
    python: str
    wall_s: float
    workers: int


def _header(doc: dict[str, Any], h: Header) -> str:
    meta = doc["meta"]
    return "\n".join(
        [
            f"# Gate simulation study ({meta['grid']} grid)",
            "",
            f"- Command: `python -m sim.study{' --quick' if meta['grid'] == 'quick' else ''}`",
            f"- Python {h.python} (results reproduce byte for byte on the same minor "
            f"version, {meta['python']}); master seed {meta['master_seed']}",
            f"- Replications: {meta['reps']:,} per single-metric cell, "
            f"{meta['suite_reps']:,} per suite-level cell, "
            f"{meta['verify_per_size']:,} verification suites per size",
            f"- Gate posterior: {meta['gate_draws']:,} draws, seed {meta['gate_seed']} "
            "(the `GateSpec` defaults)",
            f"- Wall time: {h.wall_s:.0f} s on {h.workers} worker process(es). This line and "
            "the Python patch version are the only ones that change between reruns.",
        ]
    )


def _mc_note(doc: dict[str, Any]) -> str:
    meta = doc["meta"]
    s1, s2 = mc_se(0.05, meta["reps"]), mc_se(0.05, meta["suite_reps"])
    h1, h2 = mc_se(0.5, meta["reps"]), mc_se(0.5, meta["suite_reps"])
    return (
        f"Monte Carlo error: a block rate near 0.05 has a standard error of {s1:.4f} in a "
        f"single-metric cell and {s2:.4f} in a suite cell; the largest standard error, at a "
        f"rate of 0.5, is {h1:.4f} and {h2:.4f}. Rules are compared on the same simulated "
        "tables, so a difference between two rules in one cell is smaller noise than that. "
        "The worst rate over many cells is biased upwards by the noise (by about two to "
        "three standard errors over a few hundred cells), so the threshold search errs on "
        "the strict side; the exact sweep has no such bias. A different master seed could "
        "move a threshold whose worst rate sits within a few standard errors of 0.05."
    )


def _recommendation(doc: dict[str, Any]) -> str:
    rec = doc["recommendation"]
    rows = {r["threshold"]: r for r in rec["per_threshold"]}
    now = rows[f"{CURRENT_THRESHOLD:.2f}"]
    lines = ["## Recommendation", ""]
    if rec["threshold"] is None:
        lines.append(
            "No threshold on the grid meets the target of a wrong block in at most "
            f"{rec['target']:.0%} of no-change runs everywhere. Do not change the default on "
            "this evidence; see the sweep table."
        )
        return "\n".join(lines)
    chosen = rows[rec["threshold"]]
    cost, tol = rec["miss_cost"], rec["tolerated"]
    fine = chosen["exact"]
    lines += [
        f"**Set `p_threshold` to {rec['threshold']}.** It is the smallest threshold on the "
        f"study's grid at which every no-change block rate is at most {rec['target']:.2f}: "
        f"the worst single-metric false-block rate is {chosen['single']['rate']:.4f} "
        f"({chosen['single']['at']}; {chosen['single']['plus_2se']:.4f} with two Monte Carlo "
        f"standard errors added) and the worst suite-level rate with the Holm step-down is "
        f"{chosen['holm']['rate']:.4f} ({chosen['holm']['at']}; "
        f"{chosen['holm']['plus_2se']:.4f} with two standard errors).",
        "",
    ]
    if fine:
        lines += [
            "Off the simulated grid, the exact single-metric false-block rate (no "
            f"simulation, every suite size from {doc['exact']['grid']['sizes'][0]} to "
            f"{doc['exact']['grid']['sizes'][1]} and every discordance from "
            f"{doc['exact']['grid']['discordances'][0]} to "
            f"{doc['exact']['grid']['discordances'][1]} in steps of 0.01) is at most "
            f"{fine['worst']:.4f} (n={fine['n']}, discordance={fine['discordance']}). Suite-level "
            "rates were simulated only on the coarse grid.",
            "",
        ]
    if tol and tol["inside"] is not None:
        lines += [
            "**What the target does not cover.** It is about pull requests that changed "
            "nothing. A real drop inside the tolerance is also one the gate should pass, "
            f"and at {rec['threshold']} it is blocked in up to {tol['inside']:.4f} of runs "
            f"({tol['inside_at']}); a drop exactly at the tolerance in up to "
            f"{tol['at']:.4f} ({tol['at_at']}). No threshold controls that, because "
            "`p_worse` measures evidence of any drop (see Tolerance).",
            "",
        ]
    lines += [
        f"At the current {CURRENT_THRESHOLD:.2f} the worst rates are "
        f"{now['single']['rate']:.4f} single-metric ({now['single']['at']}) and "
        f"{now['holm']['rate']:.4f} suite-level ({now['holm']['at']}).",
        "",
        f"Cost: across the single-metric cells with a real drop, the miss rate rises by "
        f"{cost['mean_rise']:.4f} on average and by at most {cost['max_rise']:.4f} "
        f"({cost['at']}).",
    ]
    below = [r for r in rec["per_threshold"] if float(r["threshold"]) < float(rec["threshold"])]
    if below:
        miss = below[-1]
        lines += [
            "",
            f"The next threshold down, {miss['threshold']}, fails: worst single-metric rate "
            f"{miss['single']['rate']:.4f}, worst Holm suite {miss['holm']['rate']:.4f} "
            f"({miss['holm']['at']}).",
        ]
    return "\n".join(lines)


SIMULATED = """\
## What was simulated

Each simulated suite is `n` paired pass-or-fail units, one trial each, no clusters. With
no real change a unit disagrees between base and head with probability `discordance`,
split evenly: `discordance / 2` pass only on base and `discordance / 2` pass only on
head. A true drop `x` adds `x` to the base-only rate, so the head pass rate is `x` below
the base pass rate and the total discordance rises to `discordance + x` (a drop of 0.10
at discordance 0.04 gives 0.14). Discordance levels are 0.04 (sparse: about one
disagreeing unit in a 30-case suite), 0.10 and 0.20. The base pass rate itself is not
simulated, because none of the four rules reads it: both-pass and both-fail units enter
every rule only through `n` (the real-gate check below builds runs whose concordant
units are split 70/30 between both-pass and both-fail, and agrees).

The four rules all block on the same two-part shape, so they differ only in the evidence
they ask for:

1. **Fixed threshold**: block when head's average is more than `max_drop` below base's.
2. **CLT paired test**: also require `Phi(-mean / se) >= p_threshold` on the per-unit
   differences.
3. **Paired bootstrap**: also require `P*(mean* < 0) >= p_threshold` under resampling of
   the pairs, computed exactly (the limit of infinitely many resamples), so it has no
   resampling noise.
4. **Shipped rule**: block when the posterior median `delta < -max_drop` and `p_worse`
   survives the Holm step-down at `alpha = 1 - p_threshold`, with the Dirichlet(1/2) paired
   posterior. `p_worse` is the shipped closed form and `delta` the shipped 20,000-draw
   posterior median with the gate's default seed.

All four rules are scored on the same simulated tables in each cell.

**Suite-level control.** A suite with `m` gated metrics draws `m` tables over the same
cases with no real change. Independent metrics draw separately. Correlated metrics share
per-case difficulty: each case draws one shared outcome, and each metric takes it with
probability `share` = 0.6 (else a fresh outcome), so two metrics take the same shared
draw for a case with probability 0.36 (the correlation of their per-case outcomes) and
each metric keeps the same marginal rates. A suite is blocked when any metric blocks,
with the Holm step-down (shipped) and without it (each metric alone at `p_threshold`).

**The fast path.** Building millions of `RunResult` objects is too slow, so rule 4 runs on
the tables directly. It still calls the shipped `binary_p_worse`, `paired_binary` (for
`delta`, cached per table) and `holm_reject`; it skips aggregation and reporting. To show
it is the real decision, random suites of 1, 2, 3, 5, 10 or 20 gated metrics, each with its own
tolerance (0, 0.02, 0.03 or 0.05), a random `p_threshold` from the sweep, and tables drawn
from the study's model with a random drop and discordance, are turned into real base and
head `RunResult` objects and judged by `kasauti.compare.compare` then
`kasauti.gate.decide`. The table below gives the measured agreement on the block (`fail`)
decision. Both sides call the same `paired_binary`, so agreement on `delta` is by
construction; what the check tests is everything around it: aggregation into units, the
paired counts, the Holm family, the float form of each comparison and the verdict order.
It does not test the study's own sampler; `tests/sim` does that against exact
enumeration, and the exact-rate table below checks the whole pipeline at `max_drop` 0."""

NOT_SIMULATED = """\
## What this study does not cover

- **Graded metrics.** They take the sign-flip permutation path, not the Dirichlet
  posterior, and are not simulated here. `tests/stats` checks that test's null rate.
- **Clusters and repeated trials.** Units are single cases with one trial. Clustered
  cases are averaged into one unit by the real gate, which usually makes the unit
  graded; that path is not covered.
- **Judge-scored metrics.** The calibration correction and the judge cap are not
  simulated; a judge's own errors add discordance this study does not model.
- **Real product data.** Discordance levels are chosen, not measured from a product's
  runs. A suite whose real no-change discordance is above 0.20 is outside the grid.
- **Mixed families.** The suite grid uses one discordance for every metric in a family
  and no real drop on any of them. Families of binary and graded metrics together are
  not simulated.
- **Other gate settings.** Only the default posterior seed and draw count are used. A
  different seed moves `delta` by Monte Carlo noise for tables whose median sits at the
  tolerance.
- **Everything outside the drop rule.** Safety, `min`, `max` and the error-rate rule
  are not part of this study.

`1 - p_worse` for a binary metric is a posterior tail probability that the gate reads as
a p-value. It is not a p-value by construction, so neither the per-metric 5% nor Holm's
family-wise guarantee is a theorem here; the tables below measure them."""

EXACT_PROSE = """\
At `max_drop` 0 the shipped single-metric false-block rate can be computed exactly (see
`sim/exact.py`): the chance that `p_worse` survives, summed over every possible table.
It is an upper bound that the simulated rate should match within Monte Carlo noise,
because the posterior median is negative whenever `p_worse` is that high. The last
column is the gap in standard errors; values beyond about 3 would point to a fault in
the sampler or the fast path."""

SINGLE_PROSE = """\
One gated metric. In the column for true drop 0.00 the number is the false-block rate;
in every other column it is the block rate, and the miss rate is one minus it."""

TOLERANCE_PROSE = """\
**`p_worse` is the evidence that head is worse at all, not the probability that the drop
exceeds `max_drop`.** The tolerance enters only through the point estimate: the rule
blocks when `delta < -max_drop` and the evidence of any drop is strong. So when the true
drop equals `max_drop`, the point estimate falls beyond the tolerance about half the time,
and in a large suite the evidence of some drop is then strong, so the block rate tends
towards one half as `n` grows. A drop inside the tolerance is still blocked whenever
noise pushes its estimate past the tolerance. The table gives the block rate for true
drops at and inside the tolerance."""


def render(doc: dict[str, Any], header: Header) -> str:
    rec = doc["recommendation"]
    now = f"{CURRENT_THRESHOLD:.2f}"
    chosen = rec["threshold"] or now
    thresholds = sorted({now, chosen})
    parts = [
        _header(doc, header),
        _recommendation(doc),
        findings.render_findings(doc),
        SIMULATED,
        "## Fast path agreement with the real gate\n\n" + tables.verification_table(doc),
        NOT_SIMULATED,
        "## Threshold sweep\n\n" + tables.sweep_table(doc),
        _mc_note(doc),
        f"## Simulation against exact rates (p_threshold {chosen})\n\n"
        + EXACT_PROSE
        + "\n\n"
        + tables.exact_check_table(doc, chosen),
        "## Single-metric block rates\n\n" + SINGLE_PROSE,
    ]
    for rule, name in tables.RULE_NAMES.items():
        at = "" if rule == "fixed" else f" at p_threshold {now}"
        parts.append(f"### Rule {name}{at}\n\n" + tables.single_rule_table(doc, rule, now))
    if chosen != now:
        parts.append(
            f"### Rule {tables.RULE_NAMES['shipped']} at p_threshold {chosen}\n\n"
            + tables.single_rule_table(doc, "shipped", chosen)
        )
    parts.append(
        "## Tolerance\n\n" + TOLERANCE_PROSE + "\n\n" + tables.tolerance_table(doc, thresholds)
    )
    for t in thresholds:
        parts.append(f"## Suite-level control at p_threshold {t}\n\n" + tables.suite_table(doc, t))
    return "\n\n".join(parts) + "\n"
