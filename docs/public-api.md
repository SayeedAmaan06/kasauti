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
| `run` | str | | Command line (`command`; required there). The token `{python}` is replaced by the interpreter running Kasauti |
| `url` | str | | Endpoint (`http`, required) or OpenAI-compatible base URL (`openai`) |
| `function` | str | | `module:function` (`python`; required there) |
| `model` | str | | Model name (`openai`; required there) |
| `system` | str | | System prompt (`openai`) |
| `api_key_env` | str | | Name of the variable holding the API key |
| `env` | list of str | `[]` | Environment variables the target may see. Nothing else is passed |
| `headers` | map of str | `{}` | HTTP headers; values may use `${NAME}` for an allowed variable |
| `timeout_s` | float | `60` | Per-call timeout; must be above 0 |
| `retries` | int | `2` | Retries after a failed call; 0 or more |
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
| `p_threshold` | float | `0.97` | A drop blocks when P(head is worse) reaches this, after Holm |
| `min_shared_cases` | int | `20` | Below this many shared units the comparison rule is skipped |

### Metric gate (`MetricGate`)

| Key | Type | Meaning |
| --- | --- | --- |
| `min` | float | Floor on the head level (higher-is-better metrics) |
| `max_drop` | float | Largest tolerated fall, head minus base |
| `max` | float | Ceiling on the head level (`cost_usd`, `latency_ms`) |
| `max_rise` | float | Largest tolerated rise (`cost_usd`, `latency_ms`) |
| `min_pass_k` | float | Floor on pass^k, the share of cases passing every trial. Needs `trials` above 1 |
| `min_consistency` | float | Floor on the share of cases whose trials all agree. Needs `trials` above 1 |

## File formats

All files are UTF-8 JSON, JSON Lines, YAML or CSV. The config, case and run formats have a
JSON Schema in `schemas/`, generated from the models by `scripts/export_schemas.py`; a test
fails when they drift. A key repeated in one YAML mapping or one JSON object is an error
that names both lines; it is never "last one wins".

| File | Schema | Model | Versioned |
| --- | --- | --- | --- |
| `kasauti.yaml` | `schemas/kasauti.config.schema.json` | `KasautiConfig` | `schema_version` |
| Cases, one JSON object per line (`.jsonl`) | `schemas/case.schema.json` | `Case` | by the config |
| Run file (`run.json`) | `schemas/run.schema.json` | `RunResult` | `manifest.schema_version` |
| Comparison file (`cmp.json`) | none | `kasauti.files.ComparisonFile` | `schema_version` |
| Rubric (`rubric.yaml`) | none | `kasauti.judge.rubric.Rubric` | `version`, and the rubric hash |
| Labels (`labels.csv` or `labels.jsonl`) | none | `kasauti.judge.labels.Label` | no |
| Calibration (`calibration.json`) | none | `Calibration` | the rubric hash, model and threshold it records |

### Rubric

YAML with `name` (text), `version` (an integer or a quoted string; `1.10` unquoted is
refused because YAML reads it as `1.1`) and `criteria`, a non-empty list of `id` (no
spaces, unique) and `question` (a yes/no question). `kasauti.judge.rubric.rubric_hash`
covers the rubric and the judge prompt, so editing either voids an old calibration.

### Labels

CSV with the header columns `id`, `output`, `human` and, optionally, `input`; every cell
is text. A `.jsonl` (or `.ndjson`) file holds one object per line with the same keys;
there `output` and `input` may be any JSON value and `human` must be a JSON boolean. In
CSV, `human` is one of `yes`, `y`, `true`, `t`, `1` or `no`, `n`, `false`, `f`, `0`, in
any case. Ids must be unique.

### Calibration

The JSON `kasauti judge calibrate` writes: `q1` (sensitivity) on `n1` positive labels,
`q0` (specificity) on `n0` negative labels, `rubric_hash`, `model` and `threshold`. A
judge-scored metric can block only when the calibration matches the check's rubric
hash, model and threshold, has 50 labels in total and at least 25 of each class, and
`q0 + q1 - 1` is 0.5 or more (`judge_can_block`).

### Comparison file

`cmp.json` holds `schema_version`, `suite`, `comparison` (a `Comparison`), `gate` (the
suite's `GateSpec` at comparison time), `judge_blocking` (metric to whether its judge may
block), `manifests` (`base` and `head`), `shortcut` and `extra_reasons`. A file with
another `schema_version` is refused.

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

Import each name from the module that defines it; every `__init__.py` is empty. The lock
file records the signature of every function below (parameters with their kinds and
defaults, and the return annotation) and every command and option of the command line, so
changing one needs a version bump.

| Module | Names |
| --- | --- |
| `kasauti` | `__version__` |
| `kasauti.models` | every model (`Case`, `TraceEvent`, `CaseOutput`, `CheckResult`, `CaseScore`, `Calibration`, `RunManifest`, `RunResult`, `MetricDelta`, `Comparison`, `Verdict`, `TargetSpec`, `CheckSpec`, `MetricGate`, `GateSpec`, `InvarianceSpec`, `SuiteConfig`, `KasautiConfig`), the aliases `Tier`, `Split`, `Status`, `MetricKind`, `TargetType`, `TraceKind`, and `SCHEMA_VERSION`, `COST_METRIC`, `LATENCY_METRIC`, `LOWER_IS_BETTER`, `INVARIANCE_METRIC`, `EXIT_OK`, `EXIT_FAIL`, `EXIT_ERROR`, `UnsupportedSchemaVersion`, `check_schema_version`, `check_target_url` |
| `kasauti.protocols` | `Target`, `Check`, `ModelClient`, `Perturbation`, `Mutator`, `Pack` |
| `kasauti.otel` | `to_otel`, `OTEL_GENAI_SEMCONV_VERSION`, `OTEL_GENAI_SCHEMA_URL` |
| `kasauti.config` | `load_config`, `check_config`, `ConfigError` |
| `kasauti.loader` | `load_cases`, `cases_hash`, `fingerprint`, `CaseFileError`, `UnsafeGlobError` |
| `kasauti.targets.factory` | `make_target`, `open_target` |
| `kasauti.runner` | `run_suite` |
| `kasauti.cache` | `Cache`, `cache_key`, `CacheDirError`, `CacheTrackingError` |
| `kasauti.checks.registry` | `build_check`, `CHECKS` |
| `kasauti.checks.scoring` | `score_outputs` |
| `kasauti.checks.text` | `normalize_text` |
| `kasauti.checks.items` | `assign` |
| `kasauti.checks.confidence` | `calibration_error`, `debiased_calibration_error`: helper functions over a run's confidences, not metrics |
| `kasauti.clients.openai_compat` | `OpenAICompatClient` |
| `kasauti.judge.rubric` | `Rubric`, `Criterion`, `load_rubric`, `rubric_hash`, `RubricFileError` |
| `kasauti.judge.check` | `JudgeCheck` |
| `kasauti.judge.labels` | `Label`, `LabelFileError`, `load_labels` |
| `kasauti.judge.calibration` | `calibrate`, `corrected`, `judge_can_block`, `youden_interval`, `describe`, `load_calibration`, `save_calibration`, `CalibrationError`, `CalibrationFileError` |
| `kasauti.stats.intervals` | `wilson` |
| `kasauti.stats.paired` | `Paired`, `paired_binary`, `paired_graded` |
| `kasauti.stats.power` | `detectable_drop` |
| `kasauti.stats.reliability` | `pass_k` |
| `kasauti.stats.multiple` | `holm_reject` |
| `kasauti.compare` | `compare` |
| `kasauti.gate` | `decide` |
| `kasauti.report.markdown` | `render_markdown` |
| `kasauti.report.json_report` | `render_json` |
| `kasauti.github` | `upsert_comment`, `write_step_summary` |
| `kasauti.perturb.generate` | `generate` |
| `kasauti.perturb.invariance` | `score_invariance` |
| `kasauti.perturb.operators` | `OPERATORS` |
| `kasauti.pipeline` | `run_once`, `run_ci` |
| `kasauti.audit.runner` | `audit` |
| `kasauti.audit.mutators` | `MUTATORS` |
| `kasauti.audit.null_targets` | `NULL_TARGETS` |
| `kasauti.packs.registry` | `load_packs`, `get_pack` |
| `kasauti.packs.<name>.pack` | `PACK`, where `<name>` is a built-in pack: agent, classification, extraction or generation |
| `kasauti.files` | `ComparisonFile` |
| `kasauti.cli` | `app` |
| Entry point group | `kasauti.packs`: third-party packs implement `Pack` |

## CLI flags

The command line is frozen: the Action is written against it. Every command takes
`--config PATH` (default `kasauti.yaml` in the working directory), and `kasauti -v ...`
turns on debug logging. `python -m kasauti` is the same program.

```text
kasauti init --pack NAME [--dir DIR]
kasauti validate
kasauti run --suite NAME --out run.json [--split dev|holdout] [--replay] [--trials N] [--cache-dir DIR]
kasauti compare --base base.json --head head.json --out cmp.json [--suite NAME]
kasauti gate --comparison cmp.json [--suite NAME]        # exit 0, 1 or 2
kasauti report --comparison cmp.json --format md|json [--base base.json --head head.json] [--show-inputs]
kasauti ci --suite NAME --base-dir DIR [--replay] [--trials N] [--out-dir DIR] [--comment/--no-comment]
           [--pr N] [--show-inputs] [--cache-dir DIR] [--comment-author LOGIN]
kasauti perturb --suite NAME [--ops LIST] [--out cases.inv.jsonl] [--seed N]
                [--model ID] [--base-url URL] [--api-key-env NAME]
kasauti power --suite NAME [--run run.json]
kasauti judge calibrate --rubric FILE --labels FILE.csv --model ID --out calibration.json
                        [--threshold T] [--base-url URL] [--api-key-env NAME]
kasauti audit --suite NAME [--run run.json] [--seed N] [--include-judge] [--trials N]
              [--cache-dir DIR] [--format text|md]
kasauti comment --report report.md --suite NAME --pr N [--comment-author LOGIN]
```

| Command | What it does |
| --- | --- |
| `init` | Copies a pack's starter suite into `--dir` (default `.`). Refuses to overwrite any existing file. |
| `validate` | Every static check: config, cases, invariance cases, safety cases no check applies to, check construction, rubric and calibration files. One `problem:` line each, with file and line where known. |
| `run` | Runs one suite and writes a run file. `--replay` makes no target calls (a cache miss is an error). Exits 2, before any target call, when a safety case has no check or a judge check's `api_key_env` is not set; exits 2 after the run when the error rate (errored outputs plus case-trials with a check error, as the gate counts it) is over `max_error_rate` (the file is still written). |
| `compare` | Compares two run files under the suite's gate and writes `cmp.json`. |
| `gate` | Prints the verdict for `cmp.json` and exits with its code. Needs only the file. |
| `report` | Prints the report for `cmp.json`. `--show-inputs` with `--head` adds per-case details, which carry case data. `--base` is accepted and not needed: `cmp.json` holds the base side. |
| `ci` | Runs the dev split on base (`--base-dir`, same relative config path, in a child process) and head (this process), compares, gates, writes `base.json`, `head.json`, `cmp.json`, `report.md` and `report.json` to `--out-dir` (default `.kasauti/out`), prints the text report, appends the markdown to `GITHUB_STEP_SUMMARY` and, with `--comment`, upserts the sticky comment (`GITHUB_REPOSITORY`, `GITHUB_TOKEN`, `--pr`). A comment that cannot be posted is a warning and never changes the exit code. `GITHUB_TOKEN`, `ACTIONS_*`, `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STATE` and `GITHUB_STEP_SUMMARY` are removed from the environment while targets run and are never given to the base child (`python -P -m kasauti run`, no stdin, killed with its whole process tree after 6 hours). Under `GITHUB_ACTIONS=true` a `warn` verdict prints `::warning title=Kasauti::<first reason>` and `fail` or `error` prints `::error title=Kasauti::<first reason>`; `verdict=<status>` is appended to `GITHUB_OUTPUT` when it was set at start-up. A symlinked `--out-dir`, or a symlinked parent of it inside the working directory, is refused. |
| `comment` | Posts or updates the sticky comment from an existing `report.md` (repository from `GITHUB_REPOSITORY`, token from `GITHUB_TOKEN`). Reads no run file. Exits 0 with one `warning:` line when the comment cannot be posted. The Action runs `ci --no-comment` and gives the token to this step only. |
| `perturb` | Writes invariance cases from `--ops` or the suite's `invariance.ops`, to `--out` or the suite's `invariance.cases`. Model-backed ops use `--model` and the key in `--api-key-env`, with variants cached next to the output as `*.variants.jsonl`. |
| `power` | Per gated metric, the smallest drop the suite would catch 4 times in 5: from the run's trial disagreement with `--run` (two or more trials), else for discordance 0.05, 0.10 and 0.20. |
| `judge calibrate` | Judges human labels, writes the calibration and prints how firm it is. |
| `audit` | Scores recorded outputs (`--run`, else it runs the suite with `--trials` and `--cache-dir`) against do-nothing targets and planted faults. Judge checks are left out, and not built for the run, unless `--include-judge`. Prints plain text, or markdown with `--format md`. Exits 1 when the suite is broken. |

**`cmp.json`** (`kasauti.files.ComparisonFile`): `schema_version`, `suite`, `comparison`
(a `Comparison`), `gate` (the suite's `GateSpec`), `judge_blocking`, `manifests` (`base`
and `head`), `shortcut` (set when `ci` ended as pass with "no behaviour files changed")
and `extra_reasons`. A file with another `schema_version` is refused.

**The cache.** `--cache-dir` defaults to `.kasauti/cache` next to `kasauti.yaml`; `ci`
gives the base run the head's cache directory. Under `GITHUB_ACTIONS=true` a cache
directory holding git-tracked files is refused with exit 2 (and so is a runner without
git). Outputs are keyed by fingerprint, case and trial; a suite with no `fingerprint`
globs also keys them by its checkout (git commit and location), so base and head never
share outputs. List every behaviour file under `fingerprint`: a change outside the globs
does not change the key.

**Replay runs.** With `--replay` (the Action's fork path, no secrets) `ci` judges head by
the base config: cases, checks and their params, rubric and calibration files, the
invariance block, trials and gate all come from base, and head supplies only its target
spec and the files its fingerprint hashes, which key the cached outputs. No target is
called. When base has no suite of that name a replay run is `error` (exit 2), never head
only. Fork verdicts stay advisory: a binding gate needs a required workflow owned by the
base repository.

**Judge checks.** `api_key_env` may not be `GITHUB_TOKEN` or start with `ACTIONS_`, and
`base_url` follows the target URL rules (https except loopback, no metadata or
link-local hosts). Both are checked when the check is built; `run`, `ci` and `audit` also
refuse an unset key variable before any target call (`validate` does not).

**Git commits in manifests.** `git_sha` is `<sha>+dirty` when files under the config
directory (outside `.kasauti`) differ from the commit, `GITHUB_SHA` when there is no
repository, else `unknown`. Git is looked up on absolute `PATH` entries only.

**The shortcut.** `ci` ends as `pass` with "no behaviour files changed", calling no
target, only when the suite names `fingerprint` globs and the fingerprint, cases hash,
rubric hashes and the suite's checks, gate and invariance config are equal on both sides.
A base checkout without the suite runs head only: floors and safety apply and the report
says why.

Errors are `kasauti: error: <message>` on stderr, one line per problem, with no
traceback, case input, model output or secret. Exit codes: `0` pass or warn, `1` fail,
`2` error or bad config.
