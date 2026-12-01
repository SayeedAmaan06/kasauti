# Gate simulation study (full grid)

- Command: `python -m sim.study`
- Python 3.12.13 (results reproduce byte for byte on the same minor version, 3.12); master seed 20261201
- Replications: 20,000 per single-metric cell, 10,000 per suite-level cell, 2,000 verification suites per size
- Gate change: the raw paired difference, head minus base; `p_worse` is the exact closed form, so no gate setting adds Monte Carlo noise
- Wall time: 1992 s on 12 worker process(es). This line and the Python patch version are the only ones that change between reruns.

## Recommendation

**Set `p_threshold` to 0.97.** It is the smallest threshold on the study's grid at which every no-change block rate is at most 0.05: the worst single-metric false-block rate is 0.0356 (n=50, discordance=0.20, max_drop=0.00; 0.0382 with two Monte Carlo standard errors added) and the worst suite-level rate with the Holm step-down is 0.0372 (n=100, discordance=0.20, max_drop=0.00, m=10, share=0.00; 0.0410 with two standard errors).

Off the simulated grid, the exact single-metric false-block rate (no simulation, every suite size from 20 to 300 and every discordance from 0.02 to 0.3 in steps of 0.01) is at most 0.0362 (n=27, discordance=0.3). Suite-level rates were simulated only on the coarse grid.

**What the target does not cover.** It is about pull requests that changed nothing. A real drop inside the tolerance is also one the gate should pass, and at 0.97 it is blocked in up to 0.1996 of runs (drop=0.02, n=300, discordance=0.04, max_drop=0.03); a drop exactly at the tolerance in up to 0.4649 (drop=0.05, n=300, discordance=0.10, max_drop=0.05). No threshold controls that, because `p_worse` measures evidence of any drop (see Tolerance).

At the current 0.95 the worst rates are 0.0664 single-metric (n=30, discordance=0.20, max_drop=0.00) and 0.0702 suite-level (n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00).

Cost: across the single-metric cells with a real drop, the miss rate rises by 0.0665 on average and by at most 0.1681 (drop=0.10, n=30, discordance=0.04, max_drop=0.00).

The next threshold down, 0.96, fails: worst single-metric rate 0.0485, worst Holm suite 0.0599 (n=50, discordance=0.20, max_drop=0.00, m=20, share=0.00).

## What the four rules do

- **Fixed threshold.** With no real change it blocks 0.0000 to 0.4783 of runs. A difference of two averages is not a gate.
- **CLT and the shipped rule** block 0.0000 to 0.0665 and 0.0000 to 0.0664 of no-change runs at p_threshold 0.95; they never differ by more than 0.0027 in a cell. With pass-or-fail units the discrete tables leave little room between them, so on this grid the posterior gains almost nothing over the CLT.
- **Paired bootstrap** blocks 0.0000 to 0.0485 of no-change runs at 0.95, below the other two. A likely reason is that a resample whose mean is exactly 0 does not count as worse, and with few disagreeing units that tie is common. It blocks fewer real drops than the shipped rule in 133 of 144 cells with a real drop, but the rules are compared at the same nominal threshold, not at the same false-block rate, so this is not a like-for-like power comparison.

## Where the shipped rule is weak

- **Real drops are often missed, most of all on small suites.** A true drop of 0.05 with no tolerance is blocked at p_threshold 0.97 in n=30: 0.0921 to 0.1143; n=50: 0.1273 to 0.2321; n=100: 0.1944 to 0.4602; n=300: 0.4451 to 0.8783 (over the discordance levels).
- A true drop of 0.10 with no tolerance is blocked at p_threshold 0.97 in n=30: 0.2069 to 0.3247; n=50: 0.2842 to 0.5784; n=100: 0.4906 to 0.8567; n=300: 0.9075 to 0.9994 (over the discordance levels).
- **The tolerance does nothing on small suites.** At n = 30, 50 a `max_drop` of 0.05 never changes a decision on this grid: by the time the evidence is strong enough, the estimated drop is already past 0.05, because one unit is 1/n of the suite. Read `max_drop` there as a statement of intent, not a control.
- **Without the step-down, suites of many metrics block often.** At p_threshold 0.97 the worst no-change block rate without Holm is 0.5139 (n=100, discordance=0.10, max_drop=0.00, m=20, share=0.00).
- **The posterior is not a p-value.** At the current 0.95 the single-metric false-block rate reaches 0.0664, and with Holm the far tail (`alpha / m`) is read off the same posterior, so suites of 10 or 20 metrics can be worse than one metric alone. The recommendation fixes the level empirically; it does not make the posterior a p-value.
- **Discreteness.** Block rates jump between thresholds and between neighbouring sizes because a small suite has few possible tables. At n=30 the false-block rate at 0.97 is 0.0016 to 0.0333: one threshold for every size means small suites run stricter than the target, which is part of the cost in power.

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
| 30 | 2000 | 2000 | 100.0000% | 404 | 404 |
| 50 | 2000 | 2000 | 100.0000% | 750 | 750 |
| 100 | 2000 | 2000 | 100.0000% | 1187 | 1187 |
| 300 | 2000 | 2000 | 100.0000% | 1567 | 1567 |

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
| 0.90 | no | 0.1260 (0.1307) | 0.1297 (0.1364) | 0.9300 | 0.1265 (n=20, discordance=0.18) | n=100, discordance=0.04, max_drop=0.00, m=1, share=0.00 |
| 0.91 | no | 0.1260 (0.1307) | 0.1297 (0.1364) | 0.9300 | 0.1265 (n=20, discordance=0.18) | n=100, discordance=0.04, max_drop=0.00, m=1, share=0.00 |
| 0.92 | no | 0.1090 (0.1135) | 0.1144 (0.1208) | 0.9006 | 0.1101 (n=20, discordance=0.13) | n=30, discordance=0.20, max_drop=0.00, m=10, share=0.00 |
| 0.93 | no | 0.0726 (0.0763) | 0.1021 (0.1082) | 0.7809 | 0.0744 (n=45, discordance=0.3) | n=30, discordance=0.20, max_drop=0.00, m=10, share=0.00 |
| 0.94 | no | 0.0665 (0.0700) | 0.0743 (0.0795) | 0.7431 | 0.0663 (n=20, discordance=0.29) | n=100, discordance=0.20, max_drop=0.00, m=20, share=0.00 |
| 0.95 | no | 0.0664 (0.0700) | 0.0702 (0.0753) | 0.7427 | 0.0663 (n=20, discordance=0.29) | n=50, discordance=0.10, max_drop=0.00, m=1, share=0.00 |
| 0.96 | no | 0.0485 (0.0515) | 0.0599 (0.0646) | 0.6391 | 0.0509 (n=20, discordance=0.2) | n=50, discordance=0.20, max_drop=0.00, m=20, share=0.00 |
| 0.97 | yes | 0.0356 (0.0382) | 0.0372 (0.0410) | 0.5139 | 0.0362 (n=27, discordance=0.3) | n=100, discordance=0.20, max_drop=0.00, m=10, share=0.00 |
| 0.98 | yes | 0.0238 (0.0260) | 0.0301 (0.0335) | 0.3842 | 0.0247 (n=20, discordance=0.26) | n=50, discordance=0.20, max_drop=0.00, m=10, share=0.00 |
| 0.99 | yes | 0.0122 (0.0138) | 0.0162 (0.0187) | 0.2180 | 0.0122 (n=22, discordance=0.3) | n=100, discordance=0.10, max_drop=0.00, m=5, share=0.00 |

Monte Carlo error: a block rate near 0.05 has a standard error of 0.0015 in a single-metric cell and 0.0022 in a suite cell; the largest standard error, at a rate of 0.5, is 0.0035 and 0.0050. Rules are compared on the same simulated tables, so a difference between two rules in one cell is smaller noise than that. The worst rate over many cells is biased upwards by the noise (by about two to three standard errors over a few hundred cells), so the threshold search errs on the strict side; the exact sweep has no such bias. A different master seed could move a threshold whose worst rate sits within a few standard errors of 0.05.

## Simulation against exact rates (p_threshold 0.97)

At `max_drop` 0 the shipped single-metric false-block rate can be computed exactly (see
`sim/exact.py`): the chance that `p_worse` survives, summed over every possible table.
It equals the shipped rate, because the raw `delta` is negative whenever `p_worse` is
that high, so the simulated rate should match it within Monte Carlo noise. The last
column is the gap in standard errors; values beyond about 3 would point to a fault in
the sampler or the fast path.

| n | discordance | simulated (max_drop 0) | exact evidence rate | difference / SE |
| --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.0016 | 0.0017 | -0.19 |
| 30 | 0.10 | 0.0147 | 0.0164 | -1.82 |
| 30 | 0.20 | 0.0333 | 0.0340 | -0.55 |
| 50 | 0.04 | 0.0057 | 0.0071 | -2.34 |
| 50 | 0.10 | 0.0301 | 0.0302 | -0.16 |
| 50 | 0.20 | 0.0356 | 0.0351 | +0.37 |
| 100 | 0.04 | 0.0244 | 0.0243 | +0.02 |
| 100 | 0.10 | 0.0351 | 0.0350 | +0.05 |
| 100 | 0.20 | 0.0338 | 0.0325 | +1.05 |
| 300 | 0.04 | 0.0330 | 0.0336 | -0.51 |
| 300 | 0.10 | 0.0297 | 0.0311 | -1.13 |
| 300 | 0.20 | 0.0312 | 0.0300 | +1.06 |

## Single-metric block rates

One gated metric. In the column for true drop 0.00 the number is the false-block rate;
in every other column it is the block rate, and the miss rate is one minus it.

### Rule (1) fixed threshold on the difference of averages

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.02 (block) | drop 0.05 (block) | drop 0.10 (block) |
| --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.2949 | 0.5056 | 0.7282 | 0.9051 |
| 30 | 0.04 | 0.02 | 0.2949 | 0.5056 | 0.7282 | 0.9051 |
| 30 | 0.04 | 0.03 | 0.2949 | 0.5056 | 0.7282 | 0.9051 |
| 30 | 0.04 | 0.05 | 0.0746 | 0.2267 | 0.4724 | 0.7744 |
| 30 | 0.10 | 0.00 | 0.3832 | 0.5197 | 0.6819 | 0.8550 |
| 30 | 0.10 | 0.02 | 0.3832 | 0.5197 | 0.6819 | 0.8550 |
| 30 | 0.10 | 0.03 | 0.3832 | 0.5197 | 0.6819 | 0.8550 |
| 30 | 0.10 | 0.05 | 0.1868 | 0.3102 | 0.4940 | 0.7373 |
| 30 | 0.20 | 0.00 | 0.4191 | 0.5141 | 0.6450 | 0.8021 |
| 30 | 0.20 | 0.02 | 0.4191 | 0.5141 | 0.6450 | 0.8021 |
| 30 | 0.20 | 0.03 | 0.4191 | 0.5141 | 0.6450 | 0.8021 |
| 30 | 0.20 | 0.05 | 0.2681 | 0.3620 | 0.5010 | 0.6972 |
| 50 | 0.04 | 0.00 | 0.3483 | 0.6067 | 0.8370 | 0.9677 |
| 50 | 0.04 | 0.02 | 0.1315 | 0.3688 | 0.6822 | 0.9260 |
| 50 | 0.04 | 0.03 | 0.1315 | 0.3688 | 0.6822 | 0.9260 |
| 50 | 0.04 | 0.05 | 0.0357 | 0.1802 | 0.4860 | 0.8407 |
| 50 | 0.10 | 0.00 | 0.4068 | 0.5764 | 0.7713 | 0.9316 |
| 50 | 0.10 | 0.02 | 0.2448 | 0.4124 | 0.6364 | 0.8730 |
| 50 | 0.10 | 0.03 | 0.2448 | 0.4124 | 0.6364 | 0.8730 |
| 50 | 0.10 | 0.05 | 0.1273 | 0.2627 | 0.4916 | 0.7890 |
| 50 | 0.20 | 0.00 | 0.4350 | 0.5554 | 0.7117 | 0.8801 |
| 50 | 0.20 | 0.02 | 0.3159 | 0.4350 | 0.6069 | 0.8175 |
| 50 | 0.20 | 0.03 | 0.3159 | 0.4350 | 0.6069 | 0.8175 |
| 50 | 0.20 | 0.05 | 0.2130 | 0.3236 | 0.4946 | 0.7380 |
| 100 | 0.04 | 0.00 | 0.3981 | 0.7322 | 0.9426 | 0.9978 |
| 100 | 0.04 | 0.02 | 0.0983 | 0.4158 | 0.8036 | 0.9855 |
| 100 | 0.04 | 0.03 | 0.0390 | 0.2655 | 0.6902 | 0.9709 |
| 100 | 0.04 | 0.05 | 0.0046 | 0.0772 | 0.4209 | 0.9005 |
| 100 | 0.10 | 0.00 | 0.4411 | 0.6697 | 0.8777 | 0.9860 |
| 100 | 0.10 | 0.02 | 0.2111 | 0.4470 | 0.7428 | 0.9591 |
| 100 | 0.10 | 0.03 | 0.1336 | 0.3362 | 0.6502 | 0.9351 |
| 100 | 0.10 | 0.05 | 0.0406 | 0.1557 | 0.4428 | 0.8489 |
| 100 | 0.20 | 0.00 | 0.4597 | 0.6261 | 0.8193 | 0.9608 |
| 100 | 0.20 | 0.02 | 0.2878 | 0.4582 | 0.6927 | 0.9176 |
| 100 | 0.20 | 0.03 | 0.2169 | 0.3755 | 0.6181 | 0.8851 |
| 100 | 0.20 | 0.05 | 0.1106 | 0.2270 | 0.4596 | 0.7959 |
| 300 | 0.04 | 0.00 | 0.4370 | 0.9073 | 0.9984 | 1.0000 |
| 300 | 0.04 | 0.02 | 0.0306 | 0.4436 | 0.9560 | 1.0000 |
| 300 | 0.04 | 0.03 | 0.0037 | 0.2006 | 0.8601 | 0.9996 |
| 300 | 0.04 | 0.05 | 0.0000 | 0.0143 | 0.4547 | 0.9918 |
| 300 | 0.10 | 0.00 | 0.4664 | 0.8216 | 0.9850 | 1.0000 |
| 300 | 0.10 | 0.02 | 0.1189 | 0.4661 | 0.8987 | 0.9991 |
| 300 | 0.10 | 0.03 | 0.0413 | 0.2792 | 0.7965 | 0.9971 |
| 300 | 0.10 | 0.05 | 0.0026 | 0.0573 | 0.4649 | 0.9730 |
| 300 | 0.20 | 0.00 | 0.4783 | 0.7511 | 0.9569 | 0.9993 |
| 300 | 0.20 | 0.02 | 0.2033 | 0.4777 | 0.8387 | 0.9942 |
| 300 | 0.20 | 0.03 | 0.1115 | 0.3362 | 0.7386 | 0.9866 |
| 300 | 0.20 | 0.05 | 0.0234 | 0.1186 | 0.4750 | 0.9387 |

### Rule (2) CLT paired test at p_threshold 0.95

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.02 (block) | drop 0.05 (block) | drop 0.10 (block) |
| --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.04 | 0.02 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.04 | 0.03 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.04 | 0.05 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.10 | 0.00 | 0.0492 | 0.1051 | 0.2082 | 0.3905 |
| 30 | 0.10 | 0.02 | 0.0492 | 0.1051 | 0.2082 | 0.3905 |
| 30 | 0.10 | 0.03 | 0.0492 | 0.1051 | 0.2082 | 0.3905 |
| 30 | 0.10 | 0.05 | 0.0492 | 0.1051 | 0.2082 | 0.3905 |
| 30 | 0.20 | 0.00 | 0.0665 | 0.0992 | 0.1613 | 0.2903 |
| 30 | 0.20 | 0.02 | 0.0665 | 0.0992 | 0.1613 | 0.2903 |
| 30 | 0.20 | 0.03 | 0.0665 | 0.0992 | 0.1613 | 0.2903 |
| 30 | 0.20 | 0.05 | 0.0665 | 0.0992 | 0.1613 | 0.2903 |
| 50 | 0.04 | 0.00 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.04 | 0.02 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.04 | 0.03 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.04 | 0.05 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.10 | 0.00 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.10 | 0.02 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.10 | 0.03 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.10 | 0.05 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.20 | 0.00 | 0.0563 | 0.0954 | 0.1752 | 0.3599 |
| 50 | 0.20 | 0.02 | 0.0563 | 0.0954 | 0.1752 | 0.3599 |
| 50 | 0.20 | 0.03 | 0.0563 | 0.0954 | 0.1752 | 0.3599 |
| 50 | 0.20 | 0.05 | 0.0563 | 0.0954 | 0.1752 | 0.3599 |
| 100 | 0.04 | 0.00 | 0.0592 | 0.2445 | 0.5635 | 0.9043 |
| 100 | 0.04 | 0.02 | 0.0592 | 0.2445 | 0.5635 | 0.9043 |
| 100 | 0.04 | 0.03 | 0.0351 | 0.2173 | 0.5581 | 0.9042 |
| 100 | 0.04 | 0.05 | 0.0046 | 0.0767 | 0.4127 | 0.8845 |
| 100 | 0.10 | 0.00 | 0.0572 | 0.1520 | 0.3625 | 0.7504 |
| 100 | 0.10 | 0.02 | 0.0572 | 0.1520 | 0.3625 | 0.7504 |
| 100 | 0.10 | 0.03 | 0.0565 | 0.1517 | 0.3624 | 0.7504 |
| 100 | 0.10 | 0.05 | 0.0358 | 0.1280 | 0.3526 | 0.7499 |
| 100 | 0.20 | 0.00 | 0.0520 | 0.1143 | 0.2651 | 0.5815 |
| 100 | 0.20 | 0.02 | 0.0520 | 0.1143 | 0.2651 | 0.5815 |
| 100 | 0.20 | 0.03 | 0.0520 | 0.1143 | 0.2651 | 0.5815 |
| 100 | 0.20 | 0.05 | 0.0520 | 0.1143 | 0.2651 | 0.5815 |
| 300 | 0.04 | 0.00 | 0.0509 | 0.4037 | 0.9156 | 0.9997 |
| 300 | 0.04 | 0.02 | 0.0294 | 0.3911 | 0.9156 | 0.9997 |
| 300 | 0.04 | 0.03 | 0.0037 | 0.2006 | 0.8600 | 0.9996 |
| 300 | 0.04 | 0.05 | 0.0000 | 0.0143 | 0.4547 | 0.9918 |
| 300 | 0.10 | 0.00 | 0.0493 | 0.2605 | 0.7292 | 0.9921 |
| 300 | 0.10 | 0.02 | 0.0493 | 0.2605 | 0.7292 | 0.9921 |
| 300 | 0.10 | 0.03 | 0.0394 | 0.2513 | 0.7288 | 0.9921 |
| 300 | 0.10 | 0.05 | 0.0026 | 0.0573 | 0.4649 | 0.9730 |
| 300 | 0.20 | 0.00 | 0.0513 | 0.1820 | 0.5371 | 0.9415 |
| 300 | 0.20 | 0.02 | 0.0513 | 0.1820 | 0.5371 | 0.9415 |
| 300 | 0.20 | 0.03 | 0.0513 | 0.1820 | 0.5371 | 0.9415 |
| 300 | 0.20 | 0.05 | 0.0234 | 0.1186 | 0.4748 | 0.9364 |

### Rule (3) paired bootstrap (exact, infinite resamples) at p_threshold 0.95

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.02 (block) | drop 0.05 (block) | drop 0.10 (block) |
| --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0123 | 0.0648 | 0.1993 | 0.4426 |
| 30 | 0.04 | 0.02 | 0.0123 | 0.0648 | 0.1993 | 0.4426 |
| 30 | 0.04 | 0.03 | 0.0123 | 0.0648 | 0.1993 | 0.4426 |
| 30 | 0.04 | 0.05 | 0.0123 | 0.0648 | 0.1993 | 0.4426 |
| 30 | 0.10 | 0.00 | 0.0444 | 0.0905 | 0.1668 | 0.3078 |
| 30 | 0.10 | 0.02 | 0.0444 | 0.0905 | 0.1668 | 0.3078 |
| 30 | 0.10 | 0.03 | 0.0444 | 0.0905 | 0.1668 | 0.3078 |
| 30 | 0.10 | 0.05 | 0.0444 | 0.0905 | 0.1668 | 0.3078 |
| 30 | 0.20 | 0.00 | 0.0448 | 0.0673 | 0.1132 | 0.2270 |
| 30 | 0.20 | 0.02 | 0.0448 | 0.0673 | 0.1132 | 0.2270 |
| 30 | 0.20 | 0.03 | 0.0448 | 0.0673 | 0.1132 | 0.2270 |
| 30 | 0.20 | 0.05 | 0.0448 | 0.0673 | 0.1132 | 0.2270 |
| 50 | 0.04 | 0.00 | 0.0283 | 0.1251 | 0.3135 | 0.6129 |
| 50 | 0.04 | 0.02 | 0.0283 | 0.1251 | 0.3135 | 0.6129 |
| 50 | 0.04 | 0.03 | 0.0283 | 0.1251 | 0.3135 | 0.6129 |
| 50 | 0.04 | 0.05 | 0.0283 | 0.1251 | 0.3135 | 0.6129 |
| 50 | 0.10 | 0.00 | 0.0483 | 0.0943 | 0.1947 | 0.4567 |
| 50 | 0.10 | 0.02 | 0.0483 | 0.0943 | 0.1947 | 0.4567 |
| 50 | 0.10 | 0.03 | 0.0483 | 0.0943 | 0.1947 | 0.4567 |
| 50 | 0.10 | 0.05 | 0.0483 | 0.0943 | 0.1947 | 0.4567 |
| 50 | 0.20 | 0.00 | 0.0425 | 0.0761 | 0.1562 | 0.3318 |
| 50 | 0.20 | 0.02 | 0.0425 | 0.0761 | 0.1562 | 0.3318 |
| 50 | 0.20 | 0.03 | 0.0425 | 0.0761 | 0.1562 | 0.3318 |
| 50 | 0.20 | 0.05 | 0.0425 | 0.0761 | 0.1562 | 0.3318 |
| 100 | 0.04 | 0.00 | 0.0485 | 0.1835 | 0.4875 | 0.8869 |
| 100 | 0.04 | 0.02 | 0.0485 | 0.1835 | 0.4875 | 0.8869 |
| 100 | 0.04 | 0.03 | 0.0244 | 0.1563 | 0.4820 | 0.8868 |
| 100 | 0.04 | 0.05 | 0.0046 | 0.0766 | 0.4122 | 0.8804 |
| 100 | 0.10 | 0.00 | 0.0421 | 0.1286 | 0.3314 | 0.7159 |
| 100 | 0.10 | 0.02 | 0.0421 | 0.1286 | 0.3314 | 0.7159 |
| 100 | 0.10 | 0.03 | 0.0414 | 0.1283 | 0.3313 | 0.7159 |
| 100 | 0.10 | 0.05 | 0.0353 | 0.1225 | 0.3300 | 0.7159 |
| 100 | 0.20 | 0.00 | 0.0430 | 0.0942 | 0.2329 | 0.5540 |
| 100 | 0.20 | 0.02 | 0.0430 | 0.0942 | 0.2329 | 0.5540 |
| 100 | 0.20 | 0.03 | 0.0430 | 0.0942 | 0.2329 | 0.5540 |
| 100 | 0.20 | 0.05 | 0.0429 | 0.0942 | 0.2329 | 0.5540 |
| 300 | 0.04 | 0.00 | 0.0365 | 0.3661 | 0.9042 | 0.9997 |
| 300 | 0.04 | 0.02 | 0.0272 | 0.3625 | 0.9042 | 0.9997 |
| 300 | 0.04 | 0.03 | 0.0037 | 0.2006 | 0.8594 | 0.9996 |
| 300 | 0.04 | 0.05 | 0.0000 | 0.0143 | 0.4547 | 0.9918 |
| 300 | 0.10 | 0.00 | 0.0442 | 0.2452 | 0.7123 | 0.9905 |
| 300 | 0.10 | 0.02 | 0.0442 | 0.2452 | 0.7123 | 0.9905 |
| 300 | 0.10 | 0.03 | 0.0378 | 0.2404 | 0.7121 | 0.9905 |
| 300 | 0.10 | 0.05 | 0.0026 | 0.0573 | 0.4649 | 0.9730 |
| 300 | 0.20 | 0.00 | 0.0457 | 0.1681 | 0.5161 | 0.9346 |
| 300 | 0.20 | 0.02 | 0.0457 | 0.1681 | 0.5161 | 0.9346 |
| 300 | 0.20 | 0.03 | 0.0457 | 0.1681 | 0.5161 | 0.9346 |
| 300 | 0.20 | 0.05 | 0.0234 | 0.1186 | 0.4738 | 0.9328 |

### Rule (4) shipped rule: raw delta < -max_drop and Dirichlet(1/2) p_worse at p_threshold 0.95

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.02 (block) | drop 0.05 (block) | drop 0.10 (block) |
| --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.04 | 0.02 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.04 | 0.03 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.04 | 0.05 | 0.0126 | 0.0666 | 0.2107 | 0.4928 |
| 30 | 0.10 | 0.00 | 0.0492 | 0.1051 | 0.2082 | 0.3902 |
| 30 | 0.10 | 0.02 | 0.0492 | 0.1051 | 0.2082 | 0.3902 |
| 30 | 0.10 | 0.03 | 0.0492 | 0.1051 | 0.2082 | 0.3902 |
| 30 | 0.10 | 0.05 | 0.0492 | 0.1051 | 0.2082 | 0.3902 |
| 30 | 0.20 | 0.00 | 0.0664 | 0.0992 | 0.1605 | 0.2847 |
| 30 | 0.20 | 0.02 | 0.0664 | 0.0992 | 0.1605 | 0.2847 |
| 30 | 0.20 | 0.03 | 0.0664 | 0.0992 | 0.1605 | 0.2847 |
| 30 | 0.20 | 0.05 | 0.0664 | 0.0992 | 0.1605 | 0.2847 |
| 50 | 0.04 | 0.00 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.04 | 0.02 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.04 | 0.03 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.04 | 0.05 | 0.0291 | 0.1382 | 0.3706 | 0.7029 |
| 50 | 0.10 | 0.00 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.10 | 0.02 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.10 | 0.03 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.10 | 0.05 | 0.0664 | 0.1330 | 0.2608 | 0.5183 |
| 50 | 0.20 | 0.00 | 0.0563 | 0.0954 | 0.1752 | 0.3592 |
| 50 | 0.20 | 0.02 | 0.0563 | 0.0954 | 0.1752 | 0.3592 |
| 50 | 0.20 | 0.03 | 0.0563 | 0.0954 | 0.1752 | 0.3592 |
| 50 | 0.20 | 0.05 | 0.0563 | 0.0954 | 0.1752 | 0.3592 |
| 100 | 0.04 | 0.00 | 0.0592 | 0.2445 | 0.5635 | 0.9043 |
| 100 | 0.04 | 0.02 | 0.0592 | 0.2445 | 0.5635 | 0.9043 |
| 100 | 0.04 | 0.03 | 0.0351 | 0.2173 | 0.5581 | 0.9042 |
| 100 | 0.04 | 0.05 | 0.0046 | 0.0767 | 0.4127 | 0.8845 |
| 100 | 0.10 | 0.00 | 0.0572 | 0.1519 | 0.3615 | 0.7438 |
| 100 | 0.10 | 0.02 | 0.0572 | 0.1519 | 0.3615 | 0.7438 |
| 100 | 0.10 | 0.03 | 0.0565 | 0.1515 | 0.3614 | 0.7438 |
| 100 | 0.10 | 0.05 | 0.0358 | 0.1279 | 0.3516 | 0.7432 |
| 100 | 0.20 | 0.00 | 0.0493 | 0.1071 | 0.2532 | 0.5754 |
| 100 | 0.20 | 0.02 | 0.0493 | 0.1071 | 0.2532 | 0.5754 |
| 100 | 0.20 | 0.03 | 0.0493 | 0.1071 | 0.2532 | 0.5754 |
| 100 | 0.20 | 0.05 | 0.0493 | 0.1071 | 0.2532 | 0.5754 |
| 300 | 0.04 | 0.00 | 0.0527 | 0.4039 | 0.9156 | 0.9997 |
| 300 | 0.04 | 0.02 | 0.0294 | 0.3911 | 0.9156 | 0.9997 |
| 300 | 0.04 | 0.03 | 0.0037 | 0.2006 | 0.8600 | 0.9996 |
| 300 | 0.04 | 0.05 | 0.0000 | 0.0143 | 0.4547 | 0.9918 |
| 300 | 0.10 | 0.00 | 0.0493 | 0.2624 | 0.7360 | 0.9921 |
| 300 | 0.10 | 0.02 | 0.0493 | 0.2624 | 0.7360 | 0.9921 |
| 300 | 0.10 | 0.03 | 0.0394 | 0.2532 | 0.7356 | 0.9921 |
| 300 | 0.10 | 0.05 | 0.0026 | 0.0573 | 0.4649 | 0.9730 |
| 300 | 0.20 | 0.00 | 0.0515 | 0.1822 | 0.5371 | 0.9415 |
| 300 | 0.20 | 0.02 | 0.0515 | 0.1822 | 0.5371 | 0.9415 |
| 300 | 0.20 | 0.03 | 0.0515 | 0.1822 | 0.5371 | 0.9415 |
| 300 | 0.20 | 0.05 | 0.0234 | 0.1186 | 0.4748 | 0.9364 |

### Rule (4) shipped rule: raw delta < -max_drop and Dirichlet(1/2) p_worse at p_threshold 0.97

| n | discordance | max_drop | drop 0.00 (false block) | drop 0.02 (block) | drop 0.05 (block) | drop 0.10 (block) |
| --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.0016 | 0.0175 | 0.0921 | 0.3247 |
| 30 | 0.04 | 0.02 | 0.0016 | 0.0175 | 0.0921 | 0.3247 |
| 30 | 0.04 | 0.03 | 0.0016 | 0.0175 | 0.0921 | 0.3247 |
| 30 | 0.04 | 0.05 | 0.0016 | 0.0175 | 0.0921 | 0.3247 |
| 30 | 0.10 | 0.00 | 0.0147 | 0.0454 | 0.1143 | 0.2741 |
| 30 | 0.10 | 0.02 | 0.0147 | 0.0454 | 0.1143 | 0.2741 |
| 30 | 0.10 | 0.03 | 0.0147 | 0.0454 | 0.1143 | 0.2741 |
| 30 | 0.10 | 0.05 | 0.0147 | 0.0454 | 0.1143 | 0.2741 |
| 30 | 0.20 | 0.00 | 0.0333 | 0.0578 | 0.1029 | 0.2069 |
| 30 | 0.20 | 0.02 | 0.0333 | 0.0578 | 0.1029 | 0.2069 |
| 30 | 0.20 | 0.03 | 0.0333 | 0.0578 | 0.1029 | 0.2069 |
| 30 | 0.20 | 0.05 | 0.0333 | 0.0578 | 0.1029 | 0.2069 |
| 50 | 0.04 | 0.00 | 0.0057 | 0.0582 | 0.2321 | 0.5784 |
| 50 | 0.04 | 0.02 | 0.0057 | 0.0582 | 0.2321 | 0.5784 |
| 50 | 0.04 | 0.03 | 0.0057 | 0.0582 | 0.2321 | 0.5784 |
| 50 | 0.04 | 0.05 | 0.0057 | 0.0582 | 0.2321 | 0.5784 |
| 50 | 0.10 | 0.00 | 0.0301 | 0.0784 | 0.1769 | 0.4207 |
| 50 | 0.10 | 0.02 | 0.0301 | 0.0784 | 0.1769 | 0.4207 |
| 50 | 0.10 | 0.03 | 0.0301 | 0.0784 | 0.1769 | 0.4207 |
| 50 | 0.10 | 0.05 | 0.0301 | 0.0784 | 0.1769 | 0.4207 |
| 50 | 0.20 | 0.00 | 0.0356 | 0.0624 | 0.1273 | 0.2842 |
| 50 | 0.20 | 0.02 | 0.0356 | 0.0624 | 0.1273 | 0.2842 |
| 50 | 0.20 | 0.03 | 0.0356 | 0.0624 | 0.1273 | 0.2842 |
| 50 | 0.20 | 0.05 | 0.0356 | 0.0624 | 0.1273 | 0.2842 |
| 100 | 0.04 | 0.00 | 0.0244 | 0.1539 | 0.4602 | 0.8567 |
| 100 | 0.04 | 0.02 | 0.0244 | 0.1539 | 0.4602 | 0.8567 |
| 100 | 0.04 | 0.03 | 0.0244 | 0.1539 | 0.4602 | 0.8567 |
| 100 | 0.04 | 0.05 | 0.0046 | 0.0742 | 0.3903 | 0.8503 |
| 100 | 0.10 | 0.00 | 0.0351 | 0.1041 | 0.2838 | 0.6803 |
| 100 | 0.10 | 0.02 | 0.0351 | 0.1041 | 0.2838 | 0.6803 |
| 100 | 0.10 | 0.03 | 0.0351 | 0.1041 | 0.2838 | 0.6803 |
| 100 | 0.10 | 0.05 | 0.0290 | 0.0983 | 0.2825 | 0.6803 |
| 100 | 0.20 | 0.00 | 0.0338 | 0.0770 | 0.1944 | 0.4906 |
| 100 | 0.20 | 0.02 | 0.0338 | 0.0770 | 0.1944 | 0.4906 |
| 100 | 0.20 | 0.03 | 0.0338 | 0.0770 | 0.1944 | 0.4906 |
| 100 | 0.20 | 0.05 | 0.0338 | 0.0770 | 0.1944 | 0.4906 |
| 300 | 0.04 | 0.00 | 0.0330 | 0.3297 | 0.8783 | 0.9994 |
| 300 | 0.04 | 0.02 | 0.0238 | 0.3261 | 0.8783 | 0.9994 |
| 300 | 0.04 | 0.03 | 0.0037 | 0.1996 | 0.8519 | 0.9993 |
| 300 | 0.04 | 0.05 | 0.0000 | 0.0143 | 0.4547 | 0.9918 |
| 300 | 0.10 | 0.00 | 0.0297 | 0.1899 | 0.6473 | 0.9839 |
| 300 | 0.10 | 0.02 | 0.0297 | 0.1899 | 0.6473 | 0.9839 |
| 300 | 0.10 | 0.03 | 0.0281 | 0.1891 | 0.6473 | 0.9839 |
| 300 | 0.10 | 0.05 | 0.0026 | 0.0573 | 0.4649 | 0.9730 |
| 300 | 0.20 | 0.00 | 0.0312 | 0.1255 | 0.4451 | 0.9075 |
| 300 | 0.20 | 0.02 | 0.0312 | 0.1255 | 0.4451 | 0.9075 |
| 300 | 0.20 | 0.03 | 0.0312 | 0.1255 | 0.4451 | 0.9075 |
| 300 | 0.20 | 0.05 | 0.0232 | 0.1144 | 0.4410 | 0.9075 |

## Tolerance

**`p_worse` is the evidence that head is worse at all, not the probability that the drop
exceeds `max_drop`.** The tolerance enters only through the point estimate: the rule
blocks when `delta < -max_drop` and the evidence of any drop is strong. So when the true
drop equals `max_drop`, the point estimate falls beyond the tolerance about half the time,
and in a large suite the evidence of some drop is then strong, so the block rate tends
towards one half as `n` grows. A drop inside the tolerance is still blocked whenever
noise pushes its estimate past the tolerance. The table gives the block rate for true
drops at and inside the tolerance.

| n | discordance | drop 0.02, max_drop 0.02, p_threshold 0.95 | drop 0.05, max_drop 0.05, p_threshold 0.95 | drop 0.02, max_drop 0.03, p_threshold 0.95 | drop 0.02, max_drop 0.05, p_threshold 0.95 | drop 0.02, max_drop 0.02, p_threshold 0.97 | drop 0.05, max_drop 0.05, p_threshold 0.97 | drop 0.02, max_drop 0.03, p_threshold 0.97 | drop 0.02, max_drop 0.05, p_threshold 0.97 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.0666 | 0.2107 | 0.0666 | 0.0666 | 0.0175 | 0.0921 | 0.0175 | 0.0175 |
| 30 | 0.10 | 0.1051 | 0.2082 | 0.1051 | 0.1051 | 0.0454 | 0.1143 | 0.0454 | 0.0454 |
| 30 | 0.20 | 0.0992 | 0.1605 | 0.0992 | 0.0992 | 0.0578 | 0.1029 | 0.0578 | 0.0578 |
| 50 | 0.04 | 0.1382 | 0.3706 | 0.1382 | 0.1382 | 0.0582 | 0.2321 | 0.0582 | 0.0582 |
| 50 | 0.10 | 0.1330 | 0.2608 | 0.1330 | 0.1330 | 0.0784 | 0.1769 | 0.0784 | 0.0784 |
| 50 | 0.20 | 0.0954 | 0.1752 | 0.0954 | 0.0954 | 0.0624 | 0.1273 | 0.0624 | 0.0624 |
| 100 | 0.04 | 0.2445 | 0.4127 | 0.2173 | 0.0767 | 0.1539 | 0.3903 | 0.1539 | 0.0742 |
| 100 | 0.10 | 0.1519 | 0.3516 | 0.1515 | 0.1279 | 0.1041 | 0.2825 | 0.1041 | 0.0983 |
| 100 | 0.20 | 0.1071 | 0.2532 | 0.1071 | 0.1071 | 0.0770 | 0.1944 | 0.0770 | 0.0770 |
| 300 | 0.04 | 0.3911 | 0.4547 | 0.2006 | 0.0143 | 0.3261 | 0.4547 | 0.1996 | 0.0143 |
| 300 | 0.10 | 0.2624 | 0.4649 | 0.2532 | 0.0573 | 0.1899 | 0.4649 | 0.1891 | 0.0573 |
| 300 | 0.20 | 0.1822 | 0.4748 | 0.1822 | 0.1186 | 0.1255 | 0.4410 | 0.1255 | 0.1144 |

## Suite-level control at p_threshold 0.95

| n | discordance | share | max_drop | m=1 Holm | m=5 Holm | m=10 Holm | m=20 Holm | m=1 no Holm | m=5 no Holm | m=10 no Holm | m=20 no Holm |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.00 | 0.0123 | 0.0012 | 0.0002 | 0.0000 | 0.0123 | 0.0590 | 0.1166 | 0.2262 |
| 30 | 0.04 | 0.00 | 0.02 | 0.0123 | 0.0012 | 0.0002 | 0.0000 | 0.0123 | 0.0590 | 0.1166 | 0.2262 |
| 30 | 0.04 | 0.00 | 0.05 | 0.0123 | 0.0012 | 0.0002 | 0.0000 | 0.0123 | 0.0590 | 0.1166 | 0.2262 |
| 30 | 0.04 | 0.60 | 0.00 | - | 0.0008 | 0.0000 | 0.0000 | - | 0.0493 | 0.0889 | 0.1361 |
| 30 | 0.04 | 0.60 | 0.02 | - | 0.0008 | 0.0000 | 0.0000 | - | 0.0493 | 0.0889 | 0.1361 |
| 30 | 0.04 | 0.60 | 0.05 | - | 0.0008 | 0.0000 | 0.0000 | - | 0.0493 | 0.0889 | 0.1361 |
| 30 | 0.10 | 0.00 | 0.00 | 0.0546 | 0.0230 | 0.0100 | 0.0034 | 0.0546 | 0.2285 | 0.4075 | 0.6385 |
| 30 | 0.10 | 0.00 | 0.02 | 0.0546 | 0.0230 | 0.0100 | 0.0034 | 0.0546 | 0.2285 | 0.4075 | 0.6385 |
| 30 | 0.10 | 0.00 | 0.05 | 0.0546 | 0.0230 | 0.0100 | 0.0034 | 0.0546 | 0.2285 | 0.4075 | 0.6385 |
| 30 | 0.10 | 0.60 | 0.00 | - | 0.0181 | 0.0066 | 0.0027 | - | 0.1825 | 0.2882 | 0.4204 |
| 30 | 0.10 | 0.60 | 0.02 | - | 0.0181 | 0.0066 | 0.0027 | - | 0.1825 | 0.2882 | 0.4204 |
| 30 | 0.10 | 0.60 | 0.05 | - | 0.0181 | 0.0066 | 0.0027 | - | 0.1825 | 0.2882 | 0.4204 |
| 30 | 0.20 | 0.00 | 0.00 | 0.0628 | 0.0577 | 0.0524 | 0.0373 | 0.0628 | 0.2821 | 0.4894 | 0.7427 |
| 30 | 0.20 | 0.00 | 0.02 | 0.0628 | 0.0577 | 0.0524 | 0.0373 | 0.0628 | 0.2821 | 0.4894 | 0.7427 |
| 30 | 0.20 | 0.00 | 0.05 | 0.0628 | 0.0577 | 0.0524 | 0.0373 | 0.0628 | 0.2821 | 0.4894 | 0.7427 |
| 30 | 0.20 | 0.60 | 0.00 | - | 0.0510 | 0.0473 | 0.0345 | - | 0.2328 | 0.3588 | 0.4968 |
| 30 | 0.20 | 0.60 | 0.02 | - | 0.0510 | 0.0473 | 0.0345 | - | 0.2328 | 0.3588 | 0.4968 |
| 30 | 0.20 | 0.60 | 0.05 | - | 0.0510 | 0.0473 | 0.0345 | - | 0.2328 | 0.3588 | 0.4968 |
| 50 | 0.04 | 0.00 | 0.00 | 0.0303 | 0.0066 | 0.0016 | 0.0004 | 0.0303 | 0.1533 | 0.2638 | 0.4729 |
| 50 | 0.04 | 0.00 | 0.02 | 0.0303 | 0.0066 | 0.0016 | 0.0004 | 0.0303 | 0.1533 | 0.2638 | 0.4729 |
| 50 | 0.04 | 0.00 | 0.05 | 0.0303 | 0.0066 | 0.0016 | 0.0004 | 0.0303 | 0.1533 | 0.2638 | 0.4729 |
| 50 | 0.04 | 0.60 | 0.00 | - | 0.0073 | 0.0024 | 0.0005 | - | 0.1224 | 0.1942 | 0.2904 |
| 50 | 0.04 | 0.60 | 0.02 | - | 0.0073 | 0.0024 | 0.0005 | - | 0.1224 | 0.1942 | 0.2904 |
| 50 | 0.04 | 0.60 | 0.05 | - | 0.0073 | 0.0024 | 0.0005 | - | 0.1224 | 0.1942 | 0.2904 |
| 50 | 0.10 | 0.00 | 0.00 | 0.0702 | 0.0464 | 0.0383 | 0.0215 | 0.0702 | 0.2791 | 0.4875 | 0.7317 |
| 50 | 0.10 | 0.00 | 0.02 | 0.0702 | 0.0464 | 0.0383 | 0.0215 | 0.0702 | 0.2791 | 0.4875 | 0.7317 |
| 50 | 0.10 | 0.00 | 0.05 | 0.0702 | 0.0464 | 0.0383 | 0.0215 | 0.0702 | 0.2791 | 0.4875 | 0.7317 |
| 50 | 0.10 | 0.60 | 0.00 | - | 0.0450 | 0.0335 | 0.0189 | - | 0.2282 | 0.3518 | 0.4830 |
| 50 | 0.10 | 0.60 | 0.02 | - | 0.0450 | 0.0335 | 0.0189 | - | 0.2282 | 0.3518 | 0.4830 |
| 50 | 0.10 | 0.60 | 0.05 | - | 0.0450 | 0.0335 | 0.0189 | - | 0.2282 | 0.3518 | 0.4830 |
| 50 | 0.20 | 0.00 | 0.00 | 0.0559 | 0.0521 | 0.0632 | 0.0599 | 0.0559 | 0.2505 | 0.4426 | 0.6890 |
| 50 | 0.20 | 0.00 | 0.02 | 0.0559 | 0.0521 | 0.0632 | 0.0599 | 0.0559 | 0.2505 | 0.4426 | 0.6890 |
| 50 | 0.20 | 0.00 | 0.05 | 0.0559 | 0.0521 | 0.0632 | 0.0599 | 0.0559 | 0.2505 | 0.4426 | 0.6890 |
| 50 | 0.20 | 0.60 | 0.00 | - | 0.0497 | 0.0514 | 0.0454 | - | 0.2103 | 0.3230 | 0.4546 |
| 50 | 0.20 | 0.60 | 0.02 | - | 0.0497 | 0.0514 | 0.0454 | - | 0.2103 | 0.3230 | 0.4546 |
| 50 | 0.20 | 0.60 | 0.05 | - | 0.0497 | 0.0514 | 0.0454 | - | 0.2103 | 0.3230 | 0.4546 |
| 100 | 0.04 | 0.00 | 0.00 | 0.0608 | 0.0388 | 0.0225 | 0.0133 | 0.0608 | 0.2716 | 0.4660 | 0.7106 |
| 100 | 0.04 | 0.00 | 0.02 | 0.0608 | 0.0388 | 0.0225 | 0.0133 | 0.0608 | 0.2716 | 0.4660 | 0.7106 |
| 100 | 0.04 | 0.00 | 0.05 | 0.0036 | 0.0131 | 0.0225 | 0.0133 | 0.0036 | 0.0177 | 0.0367 | 0.0705 |
| 100 | 0.04 | 0.60 | 0.00 | - | 0.0311 | 0.0181 | 0.0090 | - | 0.2199 | 0.3343 | 0.4595 |
| 100 | 0.04 | 0.60 | 0.02 | - | 0.0311 | 0.0181 | 0.0090 | - | 0.2199 | 0.3343 | 0.4595 |
| 100 | 0.04 | 0.60 | 0.05 | - | 0.0104 | 0.0181 | 0.0090 | - | 0.0140 | 0.0286 | 0.0470 |
| 100 | 0.10 | 0.00 | 0.00 | 0.0561 | 0.0565 | 0.0627 | 0.0556 | 0.0561 | 0.2602 | 0.4454 | 0.7016 |
| 100 | 0.10 | 0.00 | 0.02 | 0.0561 | 0.0565 | 0.0627 | 0.0556 | 0.0561 | 0.2602 | 0.4454 | 0.7016 |
| 100 | 0.10 | 0.00 | 0.05 | 0.0324 | 0.0516 | 0.0627 | 0.0556 | 0.0324 | 0.1675 | 0.2924 | 0.5151 |
| 100 | 0.10 | 0.60 | 0.00 | - | 0.0532 | 0.0570 | 0.0454 | - | 0.2149 | 0.3282 | 0.4521 |
| 100 | 0.10 | 0.60 | 0.02 | - | 0.0532 | 0.0570 | 0.0454 | - | 0.2149 | 0.3282 | 0.4521 |
| 100 | 0.10 | 0.60 | 0.05 | - | 0.0480 | 0.0570 | 0.0454 | - | 0.1406 | 0.2255 | 0.3248 |
| 100 | 0.20 | 0.00 | 0.00 | 0.0508 | 0.0551 | 0.0600 | 0.0496 | 0.0508 | 0.2210 | 0.3839 | 0.6293 |
| 100 | 0.20 | 0.00 | 0.02 | 0.0508 | 0.0551 | 0.0600 | 0.0496 | 0.0508 | 0.2210 | 0.3839 | 0.6293 |
| 100 | 0.20 | 0.00 | 0.05 | 0.0507 | 0.0551 | 0.0600 | 0.0496 | 0.0507 | 0.2204 | 0.3831 | 0.6285 |
| 100 | 0.20 | 0.60 | 0.00 | - | 0.0499 | 0.0480 | 0.0400 | - | 0.1844 | 0.2728 | 0.4155 |
| 100 | 0.20 | 0.60 | 0.02 | - | 0.0499 | 0.0480 | 0.0400 | - | 0.1844 | 0.2728 | 0.4155 |
| 100 | 0.20 | 0.60 | 0.05 | - | 0.0499 | 0.0480 | 0.0400 | - | 0.1842 | 0.2725 | 0.4151 |
| 300 | 0.04 | 0.00 | 0.00 | 0.0548 | 0.0546 | 0.0667 | 0.0520 | 0.0548 | 0.2394 | 0.4331 | 0.6622 |
| 300 | 0.04 | 0.00 | 0.02 | 0.0305 | 0.0521 | 0.0642 | 0.0520 | 0.0305 | 0.1342 | 0.2560 | 0.4414 |
| 300 | 0.04 | 0.00 | 0.05 | 0.0000 | 0.0001 | 0.0000 | 0.0002 | 0.0000 | 0.0001 | 0.0000 | 0.0002 |
| 300 | 0.04 | 0.60 | 0.00 | - | 0.0509 | 0.0533 | 0.0441 | - | 0.1947 | 0.3167 | 0.4360 |
| 300 | 0.04 | 0.60 | 0.02 | - | 0.0474 | 0.0509 | 0.0441 | - | 0.1131 | 0.1925 | 0.2877 |
| 300 | 0.04 | 0.60 | 0.05 | - | 0.0000 | 0.0001 | 0.0000 | - | 0.0000 | 0.0001 | 0.0000 |
| 300 | 0.10 | 0.00 | 0.00 | 0.0508 | 0.0492 | 0.0526 | 0.0549 | 0.0508 | 0.2280 | 0.4013 | 0.6366 |
| 300 | 0.10 | 0.00 | 0.02 | 0.0508 | 0.0492 | 0.0526 | 0.0549 | 0.0508 | 0.2280 | 0.4013 | 0.6366 |
| 300 | 0.10 | 0.00 | 0.05 | 0.0025 | 0.0130 | 0.0232 | 0.0357 | 0.0025 | 0.0131 | 0.0243 | 0.0477 |
| 300 | 0.10 | 0.60 | 0.00 | - | 0.0469 | 0.0440 | 0.0431 | - | 0.1731 | 0.2910 | 0.4119 |
| 300 | 0.10 | 0.60 | 0.02 | - | 0.0469 | 0.0440 | 0.0431 | - | 0.1731 | 0.2910 | 0.4116 |
| 300 | 0.10 | 0.60 | 0.05 | - | 0.0102 | 0.0190 | 0.0289 | - | 0.0102 | 0.0203 | 0.0389 |
| 300 | 0.20 | 0.00 | 0.00 | 0.0510 | 0.0557 | 0.0526 | 0.0493 | 0.0510 | 0.2313 | 0.3970 | 0.6387 |
| 300 | 0.20 | 0.00 | 0.02 | 0.0510 | 0.0557 | 0.0526 | 0.0493 | 0.0510 | 0.2313 | 0.3970 | 0.6387 |
| 300 | 0.20 | 0.00 | 0.05 | 0.0228 | 0.0557 | 0.0526 | 0.0493 | 0.0228 | 0.1138 | 0.2022 | 0.3640 |
| 300 | 0.20 | 0.60 | 0.00 | - | 0.0429 | 0.0445 | 0.0417 | - | 0.1825 | 0.2991 | 0.4102 |
| 300 | 0.20 | 0.60 | 0.02 | - | 0.0429 | 0.0445 | 0.0417 | - | 0.1825 | 0.2991 | 0.4102 |
| 300 | 0.20 | 0.60 | 0.05 | - | 0.0429 | 0.0445 | 0.0417 | - | 0.0876 | 0.1568 | 0.2394 |

## Suite-level control at p_threshold 0.97

| n | discordance | share | max_drop | m=1 Holm | m=5 Holm | m=10 Holm | m=20 Holm | m=1 no Holm | m=5 no Holm | m=10 no Holm | m=20 no Holm |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 30 | 0.04 | 0.00 | 0.00 | 0.0014 | 0.0001 | 0.0000 | 0.0000 | 0.0014 | 0.0089 | 0.0152 | 0.0333 |
| 30 | 0.04 | 0.00 | 0.02 | 0.0014 | 0.0001 | 0.0000 | 0.0000 | 0.0014 | 0.0089 | 0.0152 | 0.0333 |
| 30 | 0.04 | 0.00 | 0.05 | 0.0014 | 0.0001 | 0.0000 | 0.0000 | 0.0014 | 0.0089 | 0.0152 | 0.0333 |
| 30 | 0.04 | 0.60 | 0.00 | - | 0.0000 | 0.0000 | 0.0000 | - | 0.0086 | 0.0133 | 0.0244 |
| 30 | 0.04 | 0.60 | 0.02 | - | 0.0000 | 0.0000 | 0.0000 | - | 0.0086 | 0.0133 | 0.0244 |
| 30 | 0.04 | 0.60 | 0.05 | - | 0.0000 | 0.0000 | 0.0000 | - | 0.0086 | 0.0133 | 0.0244 |
| 30 | 0.10 | 0.00 | 0.00 | 0.0150 | 0.0041 | 0.0021 | 0.0006 | 0.0150 | 0.0817 | 0.1607 | 0.2741 |
| 30 | 0.10 | 0.00 | 0.02 | 0.0150 | 0.0041 | 0.0021 | 0.0006 | 0.0150 | 0.0817 | 0.1607 | 0.2741 |
| 30 | 0.10 | 0.00 | 0.05 | 0.0150 | 0.0041 | 0.0021 | 0.0006 | 0.0150 | 0.0817 | 0.1607 | 0.2741 |
| 30 | 0.10 | 0.60 | 0.00 | - | 0.0036 | 0.0011 | 0.0004 | - | 0.0658 | 0.1145 | 0.1869 |
| 30 | 0.10 | 0.60 | 0.02 | - | 0.0036 | 0.0011 | 0.0004 | - | 0.0658 | 0.1145 | 0.1869 |
| 30 | 0.10 | 0.60 | 0.05 | - | 0.0036 | 0.0011 | 0.0004 | - | 0.0658 | 0.1145 | 0.1869 |
| 30 | 0.20 | 0.00 | 0.00 | 0.0325 | 0.0256 | 0.0182 | 0.0119 | 0.0325 | 0.1564 | 0.2910 | 0.4968 |
| 30 | 0.20 | 0.00 | 0.02 | 0.0325 | 0.0256 | 0.0182 | 0.0119 | 0.0325 | 0.1564 | 0.2910 | 0.4968 |
| 30 | 0.20 | 0.00 | 0.05 | 0.0325 | 0.0256 | 0.0182 | 0.0119 | 0.0325 | 0.1564 | 0.2910 | 0.4968 |
| 30 | 0.20 | 0.60 | 0.00 | - | 0.0223 | 0.0182 | 0.0128 | - | 0.1344 | 0.2226 | 0.3281 |
| 30 | 0.20 | 0.60 | 0.02 | - | 0.0223 | 0.0182 | 0.0128 | - | 0.1344 | 0.2226 | 0.3281 |
| 30 | 0.20 | 0.60 | 0.05 | - | 0.0223 | 0.0182 | 0.0128 | - | 0.1344 | 0.2226 | 0.3281 |
| 50 | 0.04 | 0.00 | 0.00 | 0.0061 | 0.0009 | 0.0002 | 0.0002 | 0.0061 | 0.0385 | 0.0674 | 0.1360 |
| 50 | 0.04 | 0.00 | 0.02 | 0.0061 | 0.0009 | 0.0002 | 0.0002 | 0.0061 | 0.0385 | 0.0674 | 0.1360 |
| 50 | 0.04 | 0.00 | 0.05 | 0.0061 | 0.0009 | 0.0002 | 0.0002 | 0.0061 | 0.0385 | 0.0674 | 0.1360 |
| 50 | 0.04 | 0.60 | 0.00 | - | 0.0011 | 0.0003 | 0.0001 | - | 0.0331 | 0.0576 | 0.0912 |
| 50 | 0.04 | 0.60 | 0.02 | - | 0.0011 | 0.0003 | 0.0001 | - | 0.0331 | 0.0576 | 0.0912 |
| 50 | 0.04 | 0.60 | 0.05 | - | 0.0011 | 0.0003 | 0.0001 | - | 0.0331 | 0.0576 | 0.0912 |
| 50 | 0.10 | 0.00 | 0.00 | 0.0326 | 0.0166 | 0.0122 | 0.0065 | 0.0326 | 0.1383 | 0.2726 | 0.4568 |
| 50 | 0.10 | 0.00 | 0.02 | 0.0326 | 0.0166 | 0.0122 | 0.0065 | 0.0326 | 0.1383 | 0.2726 | 0.4568 |
| 50 | 0.10 | 0.00 | 0.05 | 0.0326 | 0.0166 | 0.0122 | 0.0065 | 0.0326 | 0.1383 | 0.2726 | 0.4568 |
| 50 | 0.10 | 0.60 | 0.00 | - | 0.0191 | 0.0112 | 0.0045 | - | 0.1223 | 0.1985 | 0.2963 |
| 50 | 0.10 | 0.60 | 0.02 | - | 0.0191 | 0.0112 | 0.0045 | - | 0.1223 | 0.1985 | 0.2963 |
| 50 | 0.10 | 0.60 | 0.05 | - | 0.0191 | 0.0112 | 0.0045 | - | 0.1223 | 0.1985 | 0.2963 |
| 50 | 0.20 | 0.00 | 0.00 | 0.0333 | 0.0271 | 0.0343 | 0.0338 | 0.0333 | 0.1577 | 0.2974 | 0.5065 |
| 50 | 0.20 | 0.00 | 0.02 | 0.0333 | 0.0271 | 0.0343 | 0.0338 | 0.0333 | 0.1577 | 0.2974 | 0.5065 |
| 50 | 0.20 | 0.00 | 0.05 | 0.0333 | 0.0271 | 0.0343 | 0.0338 | 0.0333 | 0.1577 | 0.2974 | 0.5065 |
| 50 | 0.20 | 0.60 | 0.00 | - | 0.0292 | 0.0263 | 0.0244 | - | 0.1378 | 0.2167 | 0.3325 |
| 50 | 0.20 | 0.60 | 0.02 | - | 0.0292 | 0.0263 | 0.0244 | - | 0.1378 | 0.2167 | 0.3325 |
| 50 | 0.20 | 0.60 | 0.05 | - | 0.0292 | 0.0263 | 0.0244 | - | 0.1378 | 0.2167 | 0.3325 |
| 100 | 0.04 | 0.00 | 0.00 | 0.0241 | 0.0123 | 0.0075 | 0.0032 | 0.0241 | 0.1201 | 0.2224 | 0.3939 |
| 100 | 0.04 | 0.00 | 0.02 | 0.0241 | 0.0123 | 0.0075 | 0.0032 | 0.0241 | 0.1201 | 0.2224 | 0.3939 |
| 100 | 0.04 | 0.00 | 0.05 | 0.0036 | 0.0123 | 0.0075 | 0.0032 | 0.0036 | 0.0177 | 0.0364 | 0.0700 |
| 100 | 0.04 | 0.60 | 0.00 | - | 0.0093 | 0.0044 | 0.0031 | - | 0.0980 | 0.1637 | 0.2522 |
| 100 | 0.04 | 0.60 | 0.02 | - | 0.0093 | 0.0044 | 0.0031 | - | 0.0980 | 0.1637 | 0.2522 |
| 100 | 0.04 | 0.60 | 0.05 | - | 0.0093 | 0.0044 | 0.0031 | - | 0.0138 | 0.0286 | 0.0468 |
| 100 | 0.10 | 0.00 | 0.00 | 0.0328 | 0.0301 | 0.0321 | 0.0307 | 0.0328 | 0.1645 | 0.3000 | 0.5139 |
| 100 | 0.10 | 0.00 | 0.02 | 0.0328 | 0.0301 | 0.0321 | 0.0307 | 0.0328 | 0.1645 | 0.3000 | 0.5139 |
| 100 | 0.10 | 0.00 | 0.05 | 0.0257 | 0.0301 | 0.0321 | 0.0307 | 0.0257 | 0.1336 | 0.2420 | 0.4371 |
| 100 | 0.10 | 0.60 | 0.00 | - | 0.0301 | 0.0300 | 0.0278 | - | 0.1401 | 0.2263 | 0.3322 |
| 100 | 0.10 | 0.60 | 0.02 | - | 0.0301 | 0.0300 | 0.0278 | - | 0.1401 | 0.2263 | 0.3322 |
| 100 | 0.10 | 0.60 | 0.05 | - | 0.0301 | 0.0300 | 0.0278 | - | 0.1158 | 0.1891 | 0.2804 |
| 100 | 0.20 | 0.00 | 0.00 | 0.0350 | 0.0322 | 0.0372 | 0.0322 | 0.0350 | 0.1519 | 0.2785 | 0.4816 |
| 100 | 0.20 | 0.00 | 0.02 | 0.0350 | 0.0322 | 0.0372 | 0.0322 | 0.0350 | 0.1519 | 0.2785 | 0.4816 |
| 100 | 0.20 | 0.00 | 0.05 | 0.0350 | 0.0322 | 0.0372 | 0.0322 | 0.0350 | 0.1519 | 0.2784 | 0.4816 |
| 100 | 0.20 | 0.60 | 0.00 | - | 0.0294 | 0.0307 | 0.0250 | - | 0.1292 | 0.2004 | 0.3178 |
| 100 | 0.20 | 0.60 | 0.02 | - | 0.0294 | 0.0307 | 0.0250 | - | 0.1292 | 0.2004 | 0.3178 |
| 100 | 0.20 | 0.60 | 0.05 | - | 0.0294 | 0.0307 | 0.0250 | - | 0.1292 | 0.2003 | 0.3178 |
| 300 | 0.04 | 0.00 | 0.00 | 0.0336 | 0.0290 | 0.0365 | 0.0306 | 0.0336 | 0.1564 | 0.2947 | 0.4945 |
| 300 | 0.04 | 0.00 | 0.02 | 0.0247 | 0.0282 | 0.0365 | 0.0306 | 0.0247 | 0.1113 | 0.2150 | 0.3766 |
| 300 | 0.04 | 0.00 | 0.05 | 0.0000 | 0.0001 | 0.0000 | 0.0002 | 0.0000 | 0.0001 | 0.0000 | 0.0002 |
| 300 | 0.04 | 0.60 | 0.00 | - | 0.0308 | 0.0311 | 0.0300 | - | 0.1292 | 0.2197 | 0.3242 |
| 300 | 0.04 | 0.60 | 0.02 | - | 0.0291 | 0.0311 | 0.0300 | - | 0.0935 | 0.1634 | 0.2507 |
| 300 | 0.04 | 0.60 | 0.05 | - | 0.0000 | 0.0001 | 0.0000 | - | 0.0000 | 0.0001 | 0.0000 |
| 300 | 0.10 | 0.00 | 0.00 | 0.0311 | 0.0299 | 0.0287 | 0.0327 | 0.0311 | 0.1465 | 0.2715 | 0.4667 |
| 300 | 0.10 | 0.00 | 0.02 | 0.0311 | 0.0299 | 0.0287 | 0.0327 | 0.0311 | 0.1465 | 0.2715 | 0.4667 |
| 300 | 0.10 | 0.00 | 0.05 | 0.0025 | 0.0127 | 0.0191 | 0.0281 | 0.0025 | 0.0131 | 0.0243 | 0.0477 |
| 300 | 0.10 | 0.60 | 0.00 | - | 0.0278 | 0.0270 | 0.0258 | - | 0.1184 | 0.2009 | 0.3112 |
| 300 | 0.10 | 0.60 | 0.02 | - | 0.0278 | 0.0270 | 0.0258 | - | 0.1184 | 0.2009 | 0.3112 |
| 300 | 0.10 | 0.60 | 0.05 | - | 0.0097 | 0.0165 | 0.0226 | - | 0.0102 | 0.0203 | 0.0389 |
| 300 | 0.20 | 0.00 | 0.00 | 0.0311 | 0.0343 | 0.0314 | 0.0312 | 0.0311 | 0.1455 | 0.2595 | 0.4563 |
| 300 | 0.20 | 0.00 | 0.02 | 0.0311 | 0.0343 | 0.0314 | 0.0312 | 0.0311 | 0.1455 | 0.2595 | 0.4563 |
| 300 | 0.20 | 0.00 | 0.05 | 0.0223 | 0.0343 | 0.0314 | 0.0312 | 0.0223 | 0.1122 | 0.2001 | 0.3605 |
| 300 | 0.20 | 0.60 | 0.00 | - | 0.0270 | 0.0293 | 0.0255 | - | 0.1177 | 0.1975 | 0.2908 |
| 300 | 0.20 | 0.60 | 0.02 | - | 0.0270 | 0.0293 | 0.0255 | - | 0.1177 | 0.1975 | 0.2908 |
| 300 | 0.20 | 0.60 | 0.05 | - | 0.0270 | 0.0293 | 0.0255 | - | 0.0864 | 0.1551 | 0.2365 |
