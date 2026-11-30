# 0003. Four packs and label-free tests in v0.1; advanced statistics and importers in v0.2

- Status: proposed (from the v0.1 plan, awaiting approval)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

Kasauti must be usable by every product (FoodBooks, tdscheck, the next projects) while v0.1 stays near two weeks of work.

## Decision

v0.1 ships four task packs (extraction, classification, generation, agent) and label-free tests (perturbations, mutation audit). Sequential tests, prediction-powered inference and importers wait for v0.2.

## Alternative

Core only now, packs later.

## Consequences

Every product can adopt the gate now. The v0.2 list is closed to this release, so the scope does not grow again.
