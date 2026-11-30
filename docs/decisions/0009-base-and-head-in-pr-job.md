# 0009. Base and head both run inside the pull-request job

- Status: proposed (from the v0.1 plan, awaiting approval)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

Model providers can change behaviour under the same model name. A comparison against an old baseline would blame the pull request for provider drift.

## Decision

The pull-request job runs the suite on base and head on the same day. Outputs are cached by fingerprint, case and trial, so an unchanged base costs nothing after its first run.

## Alternative

A baseline file committed from main: cheaper, drifts.

## Consequences

Provider drift is removed from the comparison. A pull request pays for a base run when the cache is cold. Fork pull requests get no secrets and run from the cache only.
