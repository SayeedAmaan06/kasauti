# 0016. Graded metrics take P(worse) from a sign-flip permutation test

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 1 review" ("The drop rule, stated exactly"); `src/kasauti/stats/paired.py`; commit `bc4330e`

## Context

The plan says: "A paired Student-t interval on the per-case differences gives `D` and a one-sided `P`." The t test assumes near-normal means. Graded unit values on a small suite are often skewed, sparse or bounded, where its false-block rate is not controlled.

## Decision

For a graded metric, `p_worse` is one minus the p-value of a seeded one-sided sign-flip permutation test on the per-unit differences. Zero differences are left out; with 16 or fewer non-zero differences every sign pattern is enumerated, otherwise 10,000 seeded patterns are drawn with the add-one estimator. The Student-t interval is still reported and is labelled approximate. For `cost_usd` and `latency_ms` the differences are negated before the test, so a rise is worse.

## Alternative

The plan's paired Student-t test for both the interval and `P`.

## Consequences

The test is exact for the null "head and base are exchangeable" whatever the shape of the differences. It cannot be sure of a drop seen on few units: `p_worse <= 1 - 2**-m` for `m` non-zero differences. The interval can under-cover for skewed differences on small suites. The simulation study does not cover graded metrics; `tests/stats` checks the test's null rate.
