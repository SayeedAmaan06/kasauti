# 0002. A paired Bayesian comparison replaces the bootstrap

- Status: proposed (from the v0.1 plan, awaiting approval)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

The first draft of the plan compared base and head with a bootstrap interval.

## Decision

Pass-or-fail metrics use a paired Dirichlet(1/2, 1/2, 1/2, 1/2) posterior over the four paired counts; graded metrics use a paired Student-t interval.

## Alternative

Keep the bootstrap: simpler, less sound.

## Consequences

The research shows bootstrap intervals are too narrow on small sets, which would block merges on noise. The paired methods are more work to implement and are checked by the Wave 2 simulation study.
