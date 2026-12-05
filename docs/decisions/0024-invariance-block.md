# 0024. Invariance tests are a suite-level `invariance` block; derived cases are quality tier in their source's unit

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 1 review" ("Contract changes" and "Units"); `src/kasauti/models.py` (`InvarianceSpec`); `src/kasauti/loader.py`; commit `dfbea0b`

## Context

The plan has `kasauti perturb` write derived cases and `score_invariance(cases, outputs, fields)` score them, but no config key that tells a suite to run them, and no rule for how a derived case is counted. If each variant were its own unit, a source with five variants would weigh six times as much as other cases. Invariance is a metric, and only quality-tier scores feed metrics.

## Decision

`SuiteConfig.invariance` (`InvarianceSpec`: `cases`, `fields`, `ops`) names the derived-case file, the output paths that must not change, and the default operators. Derived cases load beside the suite's own cases, only for loaded sources, and always get tier `quality`. Their unit is the source's cluster, or `case:<source id>`, so a source and its variants are one unit. The result is the `invariance` metric, gated like any other.

## Alternative

A separate command or suite for invariance, with each derived case its own unit and keeping its source's tier.

## Consequences

Invariance needs no labels and runs in the same job and comparison as the suite. Holdout variants never ride along with dev sources. At temperature above 0, invariance should be read beside `consistency`, since it compares derived trial `t` with source trial `t`.
