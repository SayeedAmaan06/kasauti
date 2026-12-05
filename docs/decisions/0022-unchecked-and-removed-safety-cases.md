# 0022. Safety cases that could not be checked end the run as `error`; removed safety cases warn

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 1 review" ("Safety cases nobody checks"); `src/kasauti/gate.py`; `src/kasauti/aggregate.py`; commits `a56fbd5`, `8b4be1a`, `611e4f2` and `4c52c6e`

## Context

The plan's safety rule fails the gate when "a safety case fails on any trial". It does not say what happens when no check applies to a safety case, when head errored on it, or when a pull request deletes it. In each of those cases no safety result fails, so the gate would pass without having checked anything.

## Decision

A safety-tier case to which no check applies is a config error: `kasauti validate` reports it and `kasauti run` exits 2. A safety case whose head output errored, or that produced no check result, is listed in `Comparison.safety_unchecked`, and the gate returns `error` (exit code 2). An errored safety result is unchecked, not a failure. A safety-tier case present in base and absent from head is listed in `Comparison.safety_removed` and gives `warn`.

## Alternative

Treat a missing or errored safety result as a pass (fail open), or as a safety failure.

## Consequences

An outage on a safety case is reported as an outage, not as a pass or a regression. Removing a safety case does not block the merge, because suites are allowed to change, but the report names each removed case so a reviewer sees it.
