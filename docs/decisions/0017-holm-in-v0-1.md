# 0017. The Holm step-down is in v0.1 and covers cost and latency rules

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Gate order"; `src/kasauti/gate.py`; `sim/results.md`, "Where the shipped rule is weak"

## Context

The plan is inconsistent on suite-level control. Its gate rules say "The gate applies a Holm step-down to the per-metric probabilities" for "several gated quality metrics", while its beta workstream 5, Statistics II, lists "Suite-level error control" as beta work. Cost and latency are gateable in the plan but their place in the family is not stated.

## Decision

The Holm step-down ships in v0.1. Its family is every gated metric with a comparison rule that was not skipped: `max_drop` on quality metrics and `max_rise` on `cost_usd` and `latency_ms`, with `p = 1 - p_worse` and `alpha = 1 - p_threshold`. Safety, `min`, `max`, `min_pass_k`, `min_consistency` and the error-rate rule stay outside it.

## Alternative

Each metric judged alone at `p_threshold`, with suite-level control left to the beta as workstream 5 lists it.

## Consequences

Without the step-down the study's worst no-change block rate at 0.97 is 0.5139 (n=100, m=20); with it, 0.0372. Each added gated rule, including a cost or latency rule, makes every other rule in the family slightly harder to trip. Holm's family-wise guarantee is not a theorem here, because the binary `1 - p_worse` is a posterior tail, not a p-value; the study measures it instead.
