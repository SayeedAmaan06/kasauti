# 0014. The default `p_threshold` is 0.97, not 0.95

- Status: accepted
- Date: 2026-12-01
- Source: `sim/results.md`, "Recommendation"; commits `ebae080` and `cabe0ae`

## Context

The plan's gate rules fail a drop when `P >= 0.95` and call 0.95 a starting value: "The simulation study in Wave 2 sets the shipped defaults, to this target: a wrong block in at most 5% of runs where nothing changed." The study (`python -m sim.study`) measured the shipped rule on pass-or-fail suites of 30 to 300 cases. At 0.95 the worst no-change block rates were 0.0664 for one metric (n=30, discordance=0.20) and 0.0702 for a suite with the Holm step-down (n=50, discordance=0.10). Both miss the target.

## Decision

`GateSpec.p_threshold` exists and defaults to 0.97. It is the smallest threshold on the study's grid at which every no-change block rate is at most 0.05: the worst single-metric rate is 0.0356 and the worst suite-level rate with the Holm step-down is 0.0372. The next step down, 0.96, fails: worst single-metric rate 0.0485, worst Holm suite 0.0599.

## Alternative

Keep 0.95, as the plan's gate table states, and accept no-change block rates up to 0.0702.

## Consequences

Real drops are missed more often: across the single-metric cells with a real drop the miss rate rises by 0.0665 on average and by at most 0.1681. The level is fixed empirically for pass-or-fail metrics; the posterior is still not a p-value, and graded metrics, clusters, repeated trials and judge-scored metrics are outside the study.
