# 0019. Fork verdicts are advisory; same-repository authors are trusted with the job's secrets

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 1 review" ("Trust model") and "Decisions after the Wave 2 review" ("Fork verdicts are advisory"); `SECURITY.md`, "Trust model"

## Context

The plan says fork pull requests "get no secrets, so they run from the cache only" and lists an environment allowlist per target as the guard for secrets in CI. It does not say what the gate can promise about either kind of pull request. A same-repository pull request can edit `kasauti.yaml`, the cases, the target code and the workflow itself. A fork pull request runs the fork's own workflow file.

## Decision

A same-repository pull request's author is trusted with the job's secrets, as in any CI that runs pull-request code. Kasauti's guards (the environment allowlist and the rest) are defence in depth, not a sandbox; `python` targets and `custom` checks run in the Kasauti process with its full environment. A fork pull request's verdict is advisory: no code in this repository can make it binding. A binding gate needs a required workflow owned by the base repository (a ruleset). `SECURITY.md` and `docs/ci.md` say this plainly.

## Alternative

Present the allowlist as a boundary and the fork verdict as binding.

## Consequences

Write access to the repository is equivalent to access to the model keys. Fork runs still fail closed inside that limit (replay only, rules from base: see 0021), but maintainers who need a binding gate must set up a ruleset or review fork workflow diffs by hand.
