# Gate simulation study (quick grid)

- Command: `python -m sim.study --quick`
- Python 3.12.13 (results reproduce byte for byte on the same minor version, 3.12); master seed 20261201
- Replications: 1,000 per single-metric cell, 500 per suite-level cell, 12 verification suites per size
- Gate change: the raw paired difference, head minus base; `p_worse` is the exact closed form, so no gate setting adds Monte Carlo noise
- Wall time: 64 s on 12 worker process(es). This line and the Python patch version are the only ones that change between reruns.

## Recommendation

**Set `p_threshold` to 0.97.** It is the smallest threshold on the study's grid at which every no-change block rate is at most 0.05: the worst single-metric false-block rate is 0.0290 (n=50, discordance=0.10, max_drop=0.00; 0.0396 with two Monte Carlo standard errors added) and the worst suite-level rate with the Holm step-down is 0.0400 (n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00; 0.0575 with two standard errors).

Off the simulated grid, the exact single-metric false-block rate (no simulation, every suite size from 20 to 50 and every discordance from 0.04 to 0.2 in steps of 0.01) is at most 0.0360 (n=40, discordance=0.2). Suite-level rates were simulated only on the coarse grid.

At the current 0.95 the worst rates are 0.0730 single-metric (n=50, discordance=0.10, max_drop=0.00) and 0.0680 suite-level (n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00).

Cost: across the single-metric cells with a real drop, the miss rate rises by 0.1180 on average and by at most 0.1480 (drop=0.05, n=50, discordance=0.04, max_drop=0.00).

The next threshold down, 0.95, fails: worst single-metric rate 0.0730, worst Holm suite 0.0680 (n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00).

## What the four rules do

- **Fixed threshold.** With no real change it blocks 0.1400 to 0.3950 of runs. A difference of two averages is not a gate.
- **CLT and the shipped rule** block 0.0110 to 0.0730 and 0.0110 to 0.0730 of no-change runs at p_threshold 0.95; they never differ by more than 0.0000 in a cell. With pass-or-fail units the discrete tables leave little room between them, so on this grid the posterior gains almost nothing over the CLT.
- **Paired bootstrap** blocks 0.0110 to 0.0520 of no-change runs at 0.95, below the other two. A likely reason is that a resample whose mean is exactly 0 does not count as worse, and with few disagreeing units that tie is common. It blocks fewer real drops than the shipped rule in 8 of 8 cells with a real drop, but the rules are compared at the same nominal threshold, not at the same false-block rate, so this is not a like-for-like power comparison.

## Where the shipped rule is weak

- **Real drops are often missed, most of all on small suites.** A true drop of 0.05 with no tolerance is blocked at p_threshold 0.97 in n=30: 0.0810 to 0.1140; n=50: 0.1770 to 0.2440 (over the discordance levels).
- **Without the step-down, suites of many metrics block often.** At p_threshold 0.97 the worst no-change block rate without Holm is 0.1180 (n=50, discordance=0.10, max_drop=0.00, m=5, share=0.60).
- **The posterior is not a p-value.** At the current 0.95 the single-metric false-block rate reaches 0.0730, and with Holm the far tail (`alpha / m`) is read off the same posterior, so suites of 10 or 20 metrics can be worse than one metric alone. The recommendation fixes the level empirically; it does not make the posterior a p-value.
- **Discreteness.** Block rates jump between thresholds and between neighbouring sizes because a small suite has few possible tables. At n=30 the false-block rate at 0.97 is 0.0020 to 0.0130: one threshold for every size means small suites run stricter than the target, which is part of the cost in power.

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
4. **Shipped rule**: block when the raw paired difference `delta < -max_drop` (head minus
   base on shared units, as `compare` reports it) and `p_worse` survives the Holm
   step-down at `alpha = 1 - p_threshold`, with the Dirichlet(1/2) paired posterior.
   `p_worse` is the shipped closed form. With one metric it is the fixed-threshold rule
   plus the evidence requirement.

All four rules are scored on the same simulated tables in each cell.

**Suite-level control.** A suite with `m` gated metrics draws `m` tables over the same
cases with no real change. Independent metrics draw separately. Correlated metrics share
per-case difficulty: each case draws one shared outcome, and each metric takes it with
probability `share` = 0.6 (else a fresh outcome), so two metrics take the same shared
draw for a case with probability 0.36 (the correlation of their per-case outcomes) and
each metric keeps the same marginal rates. A suite is blocked when any metric blocks,
with the Holm step-down (shipped) and without it (each metric alone at `p_threshold`).

**The fast path.** Building millions of `RunResult` objects is too slow, so rule 4 runs on
the tables directly. It still calls the shipped `binary_p_worse` and `holm_reject` and
computes `delta` as `compare` does; it skips aggregation and reporting. To show
it is the real decision, random suites of 1, 2, 3, 5, 10 or 20 gated metrics, each with its own
tolerance (0, 0.02, 0.03 or 0.05), a random `p_threshold` from the sweep, and tables drawn
from the study's model with a random drop and discordance, are turned into real base and
head `RunResult` objects and judged by `kasauti.compare.compare` then
`kasauti.gate.decide`. The table below gives the measured agreement on the block (`fail`)
decision. What the check tests is everything around the two numbers: aggregation into
units, the paired counts, the raw `delta` and its float form, the Holm family and the
verdict order.
It does not test the study's own sampler; `tests/sim` does that against exact
enumeration, and the exact-rate table below checks the whole pipeline at `max_drop` 0.

## Fast path agreement with the real gate

| n | samples | agree | agreement | fast path blocks | real gate blocks |
| --- | --- | --- | --- | --- | --- |
| 30 | 12 | 12 | 100.0000% | 2 | 2 |
| 50 | 12 | 12 | 100.0000% | 4 | 4 |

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
- **Other gate settings.** The posterior seed and draw count move only the reported
  interval, which the drop rule does not read, so they are not varied.
- **Everything outside the drop rule.** Safety, `min`, `max` and the error-rate rule
  are not part of this study.

`1 - p_worse` for a binary metric is a posterior tail probability that the gate reads as
a p-value. It is not a p-value by construction, so neither the per-metric 5% nor Holm's
family-wise guarantee is a theorem here; the tables below measure them.

## Threshold sweep

| p_threshold | meets 5% everywhere | worst single-metric false block (+2 SE) | worst suite false block, Holm (+2 SE) | worst suite false block, no Holm | exact single-metric worst on the fine grid | where the worst Holm suite is |
| --- | --- | --- | --- | --- | --- | --- |
| 0.95 | no | 0.0730 (0.0895) | 0.0680 (0.0905) | 0.2980 | 0.0657 (n=30, discordance=0.2) | n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00 |
| 0.97 | yes | 0.0290 (0.0396) | 0.0400 (0.0575) | 0.1180 | 0.0360 (n=40, discordance=0.2) | n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00 |

Monte Carlo error: a block rate near 0.05 has a standard error of 0.0069 in a single-metric cell and 0.0097 in a suite cell; the largest standard error, at a rate of 0.5, is 0.0158 and 0.0224. Rules are compared on the same simulated tables, so a difference between two rules in one cell is smaller noise than that. The worst rate over many cells is biased upwards by the noise (by about two to three standard errors over a few hundred cells), so the threshold search errs on the strict side; the exact sweep has no such bias. A different master seed could move a threshold whose worst rate sits within a few standard errors of 0.05.

## Simulation against exact rates (p_threshold 0.97)

At `max_drop` 0 the shipped single-metric false-block rate can be computed exactly (see
`sim/exact.py`): the chance that `p_worse` survives, summed over every possible table.
It equals the shipped rate, because the raw `delta` is negative whenever `p_worse` is
that high, so the simulated rate should match it within Monte Carlo noise. The last
column is the gap in standard errors; values beyond about 3 would point to a fault in
the sampler or the fast path.

| n | discordance | simulated (max_drop 0) | exact evidence rate | difference / SE |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.0020 | 0.0017 | +0.23 |
| 30 | 0.10 | 0.0130 | 0.0164 | -0.84 |
| 50 | 0.04 | 0.0100 | 0.0071 | +1.10 |
| 50 | 0.10 | 0.0290 | 0.0302 | -0.23 |

## Single-metric block rates

One gated metric. In the column for true drop 0.00 the number is the false-block rate;
in every other column it is the block rate, and the miss rate is one minus it.

### Rule (1) fixed threshold on the difference of averages

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.05 (block) |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.2820 | 0.7250 |
| 30 | 0.04 | 0.02 | 0.2820 | 0.7250 |
| 30 | 0.10 | 0.00 | 0.3780 | 0.6850 |
| 30 | 0.10 | 0.02 | 0.3780 | 0.6850 |
| 50 | 0.04 | 0.00 | 0.3670 | 0.8350 |
| 50 | 0.04 | 0.02 | 0.1400 | 0.6940 |
| 50 | 0.10 | 0.00 | 0.3950 | 0.7720 |
| 50 | 0.10 | 0.02 | 0.2400 | 0.6420 |

### Rule (2) CLT paired test at p_threshold 0.95

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.05 (block) |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0110 | 0.2070 |
| 30 | 0.04 | 0.02 | 0.0110 | 0.2070 |
| 30 | 0.10 | 0.00 | 0.0420 | 0.2260 |
| 30 | 0.10 | 0.02 | 0.0420 | 0.2260 |
| 50 | 0.04 | 0.00 | 0.0370 | 0.3920 |
| 50 | 0.04 | 0.02 | 0.0370 | 0.3920 |
| 50 | 0.10 | 0.00 | 0.0730 | 0.2630 |
| 50 | 0.10 | 0.02 | 0.0730 | 0.2630 |

### Rule (3) paired bootstrap (exact, infinite resamples) at p_threshold 0.95

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.05 (block) |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0110 | 0.1870 |
| 30 | 0.04 | 0.02 | 0.0110 | 0.1870 |
| 30 | 0.10 | 0.00 | 0.0370 | 0.1750 |
| 30 | 0.10 | 0.02 | 0.0370 | 0.1750 |
| 50 | 0.04 | 0.00 | 0.0370 | 0.3360 |
| 50 | 0.04 | 0.02 | 0.0370 | 0.3360 |
| 50 | 0.10 | 0.00 | 0.0520 | 0.1920 |
| 50 | 0.10 | 0.02 | 0.0520 | 0.1920 |

### Rule (4) shipped rule: raw delta < -max_drop and Dirichlet(1/2) p_worse at p_threshold 0.95

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.05 (block) |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0110 | 0.2070 |
| 30 | 0.04 | 0.02 | 0.0110 | 0.2070 |
| 30 | 0.10 | 0.00 | 0.0420 | 0.2260 |
| 30 | 0.10 | 0.02 | 0.0420 | 0.2260 |
| 50 | 0.04 | 0.00 | 0.0370 | 0.3920 |
| 50 | 0.04 | 0.02 | 0.0370 | 0.3920 |
| 50 | 0.10 | 0.00 | 0.0730 | 0.2630 |
| 50 | 0.10 | 0.02 | 0.0730 | 0.2630 |

### Rule (4) shipped rule: raw delta < -max_drop and Dirichlet(1/2) p_worse at p_threshold 0.97

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.05 (block) |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0020 | 0.0810 |
| 30 | 0.04 | 0.02 | 0.0020 | 0.0810 |
| 30 | 0.10 | 0.00 | 0.0130 | 0.1140 |
| 30 | 0.10 | 0.02 | 0.0130 | 0.1140 |
| 50 | 0.04 | 0.00 | 0.0100 | 0.2440 |
| 50 | 0.04 | 0.02 | 0.0100 | 0.2440 |
| 50 | 0.10 | 0.00 | 0.0290 | 0.1770 |
| 50 | 0.10 | 0.02 | 0.0290 | 0.1770 |

## Tolerance

**`p_worse` is the evidence that head is worse at all, not the probability that the drop
exceeds `max_drop`.** The tolerance enters only through the point estimate: the rule
blocks when `delta < -max_drop` and the evidence of any drop is strong. So when the true
drop equals `max_drop`, the point estimate falls beyond the tolerance about half the time,
and in a large suite the evidence of some drop is then strong, so the block rate tends
towards one half as `n` grows. A drop inside the tolerance is still blocked whenever
noise pushes its estimate past the tolerance. The table gives the block rate for true
drops at and inside the tolerance.

| n | discordance |
| --- | --- |
| 30 | 0.04 |
| 30 | 0.10 |
| 50 | 0.04 |
| 50 | 0.10 |

## Suite-level control at p_threshold 0.95

| n | discordance | share | max_drop | m=1 Holm | m=5 Holm | m=1 no Holm | m=5 no Holm |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.00 | 0.0140 | 0.0000 | 0.0140 | 0.0700 |
| 30 | 0.04 | 0.60 | 0.00 | - | 0.0000 | - | 0.0340 |
| 30 | 0.10 | 0.00 | 0.00 | 0.0620 | 0.0160 | 0.0620 | 0.2020 |
| 30 | 0.10 | 0.60 | 0.00 | - | 0.0160 | - | 0.2020 |
| 50 | 0.04 | 0.00 | 0.00 | 0.0300 | 0.0060 | 0.0300 | 0.1420 |
| 50 | 0.04 | 0.60 | 0.00 | - | 0.0100 | - | 0.1300 |
| 50 | 0.10 | 0.00 | 0.00 | 0.0680 | 0.0460 | 0.0680 | 0.2980 |
| 50 | 0.10 | 0.60 | 0.00 | - | 0.0560 | - | 0.2380 |

## Suite-level control at p_threshold 0.97

| n | discordance | share | max_drop | m=1 Holm | m=5 Holm | m=1 no Holm | m=5 no Holm |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.00 | 0.0020 | 0.0000 | 0.0020 | 0.0120 |
| 30 | 0.04 | 0.60 | 0.00 | - | 0.0000 | - | 0.0060 |
| 30 | 0.10 | 0.00 | 0.00 | 0.0140 | 0.0040 | 0.0140 | 0.0700 |
| 30 | 0.10 | 0.60 | 0.00 | - | 0.0020 | - | 0.0660 |
| 50 | 0.04 | 0.00 | 0.00 | 0.0080 | 0.0040 | 0.0080 | 0.0340 |
| 50 | 0.04 | 0.60 | 0.00 | - | 0.0000 | - | 0.0340 |
| 50 | 0.10 | 0.00 | 0.00 | 0.0400 | 0.0180 | 0.0400 | 0.1160 |
| 50 | 0.10 | 0.60 | 0.00 | - | 0.0220 | - | 0.1180 |
