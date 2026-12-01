# 0010. An uncalibrated judge cannot block a merge

- Status: superseded by 0018 (a blocking judge now also needs 25 labels of each class, and a corrected metric fails only when its corrected interval excludes zero)
- Date: 2026-11-30
- Source: `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`, "Decisions and next steps"

## Context

Some metrics are scored by a model acting as judge, whose error rates are unknown until measured against human labels.

## Decision

A judge-scored metric can fail the gate only when its judge is calibrated: at least 50 human labels, and sensitivity plus specificity minus one of 0.5 or more, for the same rubric hash and model. Otherwise it is capped at `warn`.

## Alternative

Let any judge block.

## Consequences

A judge nobody measured is an opinion. Teams must label data before a judge can block; until then its drops still show as warnings.
