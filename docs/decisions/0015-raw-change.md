# 0015. The reported change is the raw head minus base difference

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 2 review" ("Change is raw"); commits `bc4330e` and `611e4f2`

## Context

The plan's gate rules say of pass-or-fail metrics: "`D` is the posterior median and `P` comes from 20,000 seeded draws." The posterior median of the Dirichlet(1/2) model is shrunk toward zero, so the number compared with `max_drop` was not the drop a reader sees in the two pass rates, and it moved with the seed when it sat near the tolerance.

## Decision

`MetricDelta.delta` is head minus base on shared units, exactly, for pass-or-fail and graded metrics alike, and `max_drop` (or `max_rise`) applies to it. The posterior or t interval is reported beside it. For pass-or-fail metrics `p_worse` is the closed form `I_1/2(n01 + 1/2, n10 + 1/2)`; the 20,000 draws now feed only the interval.

## Alternative

The plan's posterior median as `D`, with `P` estimated from the draws.

## Consequences

The change in the report equals the difference of the two pass rates on shared units, and the drop rule does not depend on the seed or the draw count. The study measures the rule in this form ("Gate change: the raw paired difference, head minus base" in `sim/results.md`). `paired_binary` still returns the posterior median as its own `delta`; `paired_change` replaces it.
