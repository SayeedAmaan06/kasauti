# 0026. Duplicate YAML and JSON keys are refused

- Status: accepted
- Date: 2026-12-01
- Source: `src/kasauti/config.py` (`duplicate_keys`); `src/kasauti/loader.py`; commit `c22594c`

## Context

The plan asks only that duplicate case ids be rejected. YAML and JSON loaders keep the last value of a repeated key and say nothing, so a fragment pasted from `docs/adopt.md` into a template could silently replace the template's accuracy check and gate block.

## Decision

`load_config` refuses a repeated YAML key at any depth and names the file and line of both copies. `kasauti validate` does the same for judge rubric files. `load_cases` refuses a repeated key in any JSON object of a case line, with its line number.

## Alternative

Accept the loaders' last-value-wins behaviour, or warn.

## Consequences

A config that loaded before may now be refused; the message says where both copies are. No setting is dropped without a message.
