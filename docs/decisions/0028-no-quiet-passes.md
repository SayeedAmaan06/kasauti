# 0028. A gate that checked nothing never passes quietly

- Status: accepted
- Date: 2026-12-01
- Source: silent-failure review of 2026-12-01; `src/kasauti/wiring.py`; `src/kasauti/manifest.py`; `src/kasauti/worktree.py`; `src/kasauti/ci.py`; `src/kasauti/gate.py`; `src/kasauti/head_losses.py`; `src/kasauti/checks/base.py`; `src/kasauti/cli.py`; `src/kasauti/commands_suite.py`; `.github/workflows/gate.yml`

## Context

A review reproduced eleven ways for the CI gate to report green while it had checked little or nothing: a fingerprint glob that matched no file made every pull request "no behaviour files changed"; a dirty tree without globs replayed stale cached outputs; a base config that could not be parsed became "head only"; cases that crashed only in head left the pairing under `max_error_rate`; a comparison skipped for every rule read as a pass; a safety case demoted to quality went unnoticed; safety checks passed on an error object or an empty trace; the reusable workflow skipped both jobs on other events; `kasauti run` and `kasauti audit` succeeded on zero cases; and invariance variants of missing sources vanished.

## Decision

Each of these now ends as `error` or `warn`, never `pass`:

- In `kasauti run` and `kasauti ci`, a `fingerprint` glob that matches no file is a config error (exit 2) naming the glob. The shortcut's key also covers the source of a `python` target's module and of every `custom` check, and the contents of every rubric and calibration file; when such a module is not a file under the config directory the shortcut is off.
- With no `fingerprint` globs and a dirty tree, the cache key also holds a hash of `git diff HEAD` and the untracked files under the config directory (`.kasauti/` excluded, at most 64 MiB). When that cannot be computed the run does not use the cache and says so in one line.
- Only a missing base config file or a missing suite is head only. A base config or cases file that exists and fails to load is `error` with its full reason.
- `Comparison.errored_in_head_only` lists cases scored in base whose every head trial errored; the gate warns, naming up to ten.
- A gate with at least one `max_drop` or `max_rise` rule warns when every such rule was skipped (no base run, no shared units, or under `min_shared_cases`). A floors-only gate is unaffected.
- `Comparison.safety_removed` lists cases that were safety-tier in base and are not safety-tier in head, deleted or demoted; the gate warns.
- On a safety-tier case, `text_never_sent`, `tool_not_called`, `no_write_without_approval` and `max_steps` given an empty trace, and `must_not_claim` whose `field` is absent, return a check error ("nothing to check"), so the case is unchecked and the run ends as `error`. `allow_empty_trace: true` and `allow_absent: true` opt out where that shape is expected. Quality-tier behaviour is unchanged.
- `gate.yml` has an `unsupported-event` job that fails, naming the event, whenever neither the pull-request job nor the holdout job runs.
- `kasauti run` with zero outputs exits 2 "no cases ran"; for `--split holdout` the message is "no cases ran: this suite has no holdout cases", which the holdout job reports as a notice. `kasauti audit` with no cases or no error-free recorded output exits 2, and says when a gated judge metric's floors were not exercised.
- Invariance cases whose source is in no split of the cases file are dropped with a count; when every one is dropped it is a config error.

## Alternative

Keep each case as a pass and rely on notes in the report, which a reviewer skims past; or fail (exit 1) instead of warn, which would block small suites and suite changes that are allowed.

## Consequences

Small suites now show `warn` on most pull requests until they reach `min_shared_cases` shared units; `docs/adopt.md` says so at levels 0 and 1. A pull request that fixes a broken glob ends as `error` until it merges, because the base run refuses the same glob. A run file written inside the tree on a dirty checkout without globs is itself a change, so write run files under `.kasauti/` there to keep cache hits. The verdict headline for `warn` no longer claims a drop was seen; the reasons say why it warned. Suites whose safety checks legitimately see no trace or no field must say so with the opt-out.
