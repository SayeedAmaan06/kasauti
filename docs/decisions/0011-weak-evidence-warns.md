# 0011. A weak-evidence drop warns instead of failing

- Status: proposed (from the v0.1 plan, awaiting approval)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

With 60 to 80 cases, many real-looking drops are within noise.

## Decision

A drop larger than `max_drop` whose probability of being worse is under the threshold gives `warn` (exit 0). `on_inconclusive: fail` makes it block.

## Alternative

`on_inconclusive: fail` as the default.

## Consequences

The gate avoids blocking on noise. Every comment prints the detectable drop so a team can see when its suite is too small to decide.
