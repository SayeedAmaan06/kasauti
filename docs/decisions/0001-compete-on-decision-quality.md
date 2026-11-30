# 0001. Compete on decision quality, not on breadth

- Status: proposed (from the v0.1 plan, awaiting approval)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

Eval tools such as promptfoo and Inspect already offer many metrics and integrations. Kasauti is a small tool built by one person.

## Decision

Kasauti competes on the quality of the merge decision: it aims to be the most trustworthy gate for suites of 50 to 300 cases.

## Alternative

More metrics and integrations.

## Consequences

A small tool cannot out-feature promptfoo or Inspect, so breadth is not pursued. Effort goes into the statistics, the simulation study that checks them, and real product numbers.
