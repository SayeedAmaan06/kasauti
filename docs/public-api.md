# Kasauti public API

This page lists everything a user, a CI pipeline or another tool may depend on. Anything
not listed here is internal and may change in any release.

A change to anything on this page is a public-surface change. It needs a higher
`kasauti.__version__` (and the matching `version` in `pyproject.toml`) in the same pull
request. `docs/public-api.lock.json` holds the machine-readable part of the surface;
`tests/repo/test_public_api.py` fails when the code and the lock disagree. To update it:

```sh
uv run python scripts/public_api.py --write     # after bumping the version
uv run python scripts/export_schemas.py         # when a model changed
```

Before 1.0, a minor version (`0.x`) may break the surface; the release notes say how.

## Config keys (`kasauti.yaml`)

The JSON Schema is `schemas/kasauti.config.schema.json`. Every relative path is
relative to the directory holding `kasauti.yaml`. Unknown keys are an error, except in a
check entry, where they become `params`.

### Top level (`KasautiConfig`)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `schema_version` | int | `1` | Format version. Any other value is refused with a clear message |
| `suites` | list of suites | required | Suite names must be unique |

### Suite (`SuiteConfig`)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `name` | str | required | Suite name, used by `--suite` |
| `target` | target | required | How to call the system under test |
| `cases` | str | required | Path to the cases `.jsonl` file |
| `checks` | list of checks | `[]` | Checks scored on every output |
| `gate` | gate | defaults | Gate rules |
| `fingerprint` | list of globs | `[]` | Files that decide behaviour; equal hashes on base and head skip the run |
| `fingerprint_env` | list of names | `[]` | Non-secret environment settings whose values enter the fingerprint. Never a secret |
| `invariance` | mapping | none | Label-free invariance tests: `cases` (derived-case JSONL), `fields` (output paths that must not change), `ops` (default operators) |
| `trials` | int | `1` | Runs per case; must be 1 or more |
| `pack` | str or null | `null` | Task pack the suite was built from |

### Target (`TargetSpec`)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `type` | `command`, `http`, `python`, `openai` | required | Kind of target |
| `run` | str | | Command line (`command`; required there) |
| `url` | str | | Endpoint (`http`, required) or OpenAI-compatible base URL (`openai`) |
| `function` | str | | `module:function` (`python`; required there) |
| `model` | str | | Model name (`openai`; required there) |
| `system` | str | | System prompt (`openai`) |
| `api_key_env` | str | | Name of the variable holding the API key |
| `env` | list of str | `[]` | Environment variables the target may see. Nothing else is passed |
| `headers` | map of str | `{}` | HTTP headers; values may use `${NAME}` for an allowed variable |
| `timeout_s` | float | `60` | Per-call timeout; must be above 0 |
| `retries` | int | `1` | Retries after a failed call; 0 or more |
| `concurrency` | int | `4` | Calls in flight; 1 or more |

### Check (`CheckSpec`)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `check` | str | required | Check name from the registry or a pack |
| `metric` | str | the check name | Metric the result feeds |
| `field` | str | | Dotted path into the output (and `expected`) |
| `tags` | list of str | `[]` | Run only on cases with one of these tags |
| `params` | map | `{}` | Check parameters; any other key in the entry is added here |

### Gate (`GateSpec`)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `metrics` | map of metric gates | `{}` | Rules per metric |
| `max_error_rate` | float | `0.05` | Above this share of errored cases the verdict is `error` |
| `on_inconclusive` | `warn` or `fail` | `warn` | What a weak-evidence drop does |
| `seed` | int | `0` | Seed for posterior draws |
| `draws` | int | `20000` | Posterior draws for binary metrics |
| `p_threshold` | float | `0.95` | A drop blocks when P(head is worse) reaches this, after Holm |
| `min_shared_cases` | int | `20` | Below this many shared units the comparison rule is skipped |

### Metric gate (`MetricGate`)

| Key | Type | Meaning |
| --- | --- | --- |
| `min` | float | Floor on the head level (higher-is-better metrics) |
| `max_drop` | float | Largest tolerated fall, head minus base |
| `max` | float | Ceiling on the head level (`cost_usd`, `latency_ms`) |
| `max_rise` | float | Largest tolerated rise (`cost_usd`, `latency_ms`) |

## File formats

All files are UTF-8 JSON or YAML. Each format has a JSON Schema in `schemas/`, generated
from the models by `scripts/export_schemas.py`; a test fails when they drift.

| File | Schema | Model | Versioned |
| --- | --- | --- | --- |
| `kasauti.yaml` | `schemas/kasauti.config.schema.json` | `KasautiConfig` | `schema_version` |
| Cases, one JSON object per line (`.jsonl`) | `schemas/case.schema.json` | `Case` | by the config |
| Run file (`run.json`) | `schemas/run.schema.json` | `RunResult` | `manifest.schema_version` |

### Case line (`Case`)

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `id` | str | required | Unique within the file |
| `input` | object | required | Sent to the target |
| `expected` | object | `{}` | Reference values read by checks |
| `tags` | list of str | `[]` | Select checks and slices |
| `tier` | `quality` or `safety` | `quality` | Safety results are never averaged; one failure fails the run |
| `split` | `dev` or `holdout` | `dev` | Holdout cases never load in pull-request runs |
| `cluster` | str or null | `null` | Cases sharing a cluster count as one unit |
| `derived_from` | str or null | `null` | Source case id of a perturbed case (`<source>~<operator>`) |

### Run file

A `RunResult`: `manifest` (suite, split, git sha, hashes, models, calibrations,
`schema_version`, `kasauti_version`, seed, start time), `outputs` (one `CaseOutput` per
case and trial) and `scores` (one `CaseScore` per case and trial). A run file with an
unknown `schema_version` is refused.

### Target I/O

A `command` target reads the case `input` as JSON on stdin and prints one JSON value. An
`http` target receives the input as a JSON POST body and answers with JSON. An object
output may carry the reserved key `_kasauti` holding `{"trace": [...], "cost_usd": 0.0}`.

### Trace events

`TraceEvent.kind` is one of `llm_call`, `tool_call`, `approval`, `write`.
`kasauti.otel.to_otel` maps an event to OpenTelemetry GenAI semantic-convention
attributes at the version in `kasauti.otel.OTEL_GENAI_SEMCONV_VERSION`.

## Exported names

Import each name from the module that defines it; every `__init__.py` is empty.
Names marked *planned* land in later waves and join the lock file when they exist.

| Module | Names |
| --- | --- |
| `kasauti` | `__version__` |
| `kasauti.models` | every model (`Case`, `TraceEvent`, `CaseOutput`, `CheckResult`, `CaseScore`, `Calibration`, `RunManifest`, `RunResult`, `MetricDelta`, `Comparison`, `Verdict`, `TargetSpec`, `CheckSpec`, `MetricGate`, `GateSpec`, `SuiteConfig`, `KasautiConfig`), the aliases `Tier`, `Split`, `Status`, `MetricKind`, `TargetType`, `TraceKind`, and `SCHEMA_VERSION`, `COST_METRIC`, `LATENCY_METRIC`, `LOWER_IS_BETTER`, `EXIT_OK`, `EXIT_FAIL`, `EXIT_ERROR`, `UnsupportedSchemaVersion`, `check_schema_version` |
| `kasauti.protocols` | `Target`, `Check`, `ModelClient`, `Perturbation`, `Mutator`, `Pack` |
| `kasauti.otel` | `to_otel`, `OTEL_GENAI_SEMCONV_VERSION`, `OTEL_GENAI_SCHEMA_URL` |
| `kasauti.config` | `load_config` (planned) |
| `kasauti.loader` | `load_cases`, `cases_hash`, `fingerprint` (planned) |
| `kasauti.checks.registry` | `build_check`, `CHECKS` (planned) |
| `kasauti.judge.calibration` | `calibrate`, `corrected`, `judge_can_block` (planned) |
| `kasauti.compare` / `kasauti.gate` | `compare` / `decide` (planned) |
| `kasauti.cli` | `app` (planned) |
| Entry point group | `kasauti.packs`: third-party packs implement `Pack` |

## CLI flags

Placeholder: filled in Wave 2 when `kasauti.cli` exists. The command line in the plan's
contract is:

```text
kasauti init --pack NAME | validate
kasauti run --suite NAME --out run.json [--split dev] [--replay] [--trials N]
kasauti compare --base base.json --head head.json --out cmp.json
kasauti gate --comparison cmp.json            # exit 0, 1 or 2
kasauti report --comparison cmp.json --format md|json
kasauti ci --suite NAME --base-dir DIR
kasauti perturb --suite NAME --ops LIST --out cases.inv.jsonl
kasauti power --suite NAME
kasauti judge calibrate --rubric FILE --labels FILE.csv
kasauti audit --suite NAME
```

Exit codes: `0` pass or warn, `1` fail, `2` error.
