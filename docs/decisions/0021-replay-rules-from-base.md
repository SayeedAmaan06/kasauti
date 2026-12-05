# 0021. Replay mode takes its rules from the base config

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 2 review" ("Fork verdicts are advisory"); `SECURITY.md`, "Fork pull requests are advisory"; commit `65fa070`

## Context

Fork pull requests run with `--replay` from the output cache. If the head config supplied the cases, checks and gate, a fork could loosen its own gate, for example by deleting a failing case or raising `max_drop`, and still replay green from cached outputs.

## Decision

In replay mode `kasauti ci` takes the cases, checks, rubrics, calibrations, invariance block, trials and gate from the base config. The head supplies only its target spec and the files the fingerprint hashes; its `python` target is never imported. A replay with no base suite of that name is an error, never a head-only run.

## Alternative

Judge the head by its own config, as a non-replay run does.

## Consequences

A replayed fork is judged by rules it cannot edit (though its verdict is still advisory, see 0019). A fork that legitimately changes cases or gate settings cannot show their effect in replay; the report says the rules came from base.
