# 0025. Command targets get `{python}`, UTF-8 child I/O and two retries by default

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Decisions after the Wave 2 review" ("Command targets"); `src/kasauti/targets/command.py`; `src/kasauti/models.py` (`TargetSpec.retries`); commits `77749f4` and `cc62f97`

## Context

The plan specifies `command` targets as "JSON on stdin and stdout" with "timeouts, retries", and no defaults. A bare `python` in a `run` line runs whatever interpreter is first on `PATH`, which may not be the one Kasauti and the target's dependencies are installed in. A child Python's stdin and stdout encoding follows the platform's locale, so non-ASCII case input did not survive on every OS. With no retries, one flaky model call turned a run into an error.

## Decision

A `run` argument that is exactly `{python}` is replaced at run time by the interpreter running Kasauti; templates, fixtures and examples use it. The child gets `PYTHONUTF8=1` and `PYTHONIOENCODING=utf-8`, its stdin is ASCII-escaped JSON, and its stdout is read as strict UTF-8. `TargetSpec.retries` defaults to 2.

## Alternative

Leave interpreter choice, encoding and retries to each suite author.

## Consequences

Pack templates run the same way on Windows, macOS and Linux. A target that fails twice and then succeeds is not an error; one that keeps failing costs up to three calls before it is. `retries` is outside the fingerprint, so changing it does not invalidate the cache.
