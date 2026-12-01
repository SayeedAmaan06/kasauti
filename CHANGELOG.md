# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 0.1.0 (unreleased)

First version. Where it differs from the build plan, see
[docs/plan-deviations.md](docs/plan-deviations.md) and the records in
[docs/decisions/](docs/decisions/).

### Added

#### Suites and configuration

- `kasauti.yaml` with versioned suites, validated by pydantic; cases in JSONL with id,
  input, expected values, tags, tier (`quality` or `safety`), split (`dev` or `holdout`),
  optional `cluster` and `derived_from`.
- JSON Schemas for the config, a case line and a run file in `schemas/`, with a test that
  fails when they drift from the models.
- Duplicate case ids, duplicate YAML keys and duplicate JSON keys are refused with file
  and line ([0026](docs/decisions/0026-duplicate-keys-refused.md)).
- Fingerprint of the files that decide behaviour; equal fingerprints on base and head end
  as `pass` with "no behaviour files changed" and make no target calls.

#### Targets and runner

- `command`, `http`, `python` and `openai` targets, with timeouts, a concurrency limit and
  `retries: 2` by default; `{python}` in a `run` line and UTF-8 child I/O
  ([0025](docs/decisions/0025-command-target-defaults.md)).
- Per-target environment allowlist; target URLs must be https except loopback hosts.
- Output cache keyed by fingerprint, case and trial; `--replay` reruns a suite with no
  target calls.
- HTTP clients ignore proxy and CA variables and `.netrc`
  ([0027](docs/decisions/0027-http-clients-ignore-proxy-env.md)).

#### Checks

- Behaviour checks: `equals`, `regex`, `json_schema`, `number_within`, `date_equals`,
  `items_match`, `must_not_claim`, `custom`.
- Agent trace checks: `tool_called`, `tool_not_called`, `tool_order`,
  `no_write_without_approval`, `max_steps`, `text_never_sent`.
- Confidence checks `silent_error` and `brier`; `calibration_error` and
  `debiased_calibration_error` as helper functions, not metrics
  ([0023](docs/decisions/0023-reliability-floors-calibration-helper.md)).

#### Judge

- Built-in OpenAI-compatible client over httpx; optional `kasauti[litellm]` extra with an
  exact pin.
- Versioned rubrics, `JudgeCheck`, `kasauti judge calibrate`, and bias-corrected judge
  metrics with a widened interval.
- A judge blocks only with a calibration of the same rubric, model and threshold, 50
  labels in total, 25 of each class and J of 0.5 or more
  ([0018](docs/decisions/0018-judge-blocking-rule.md)).

#### Statistics and the gate

- Paired comparison by unit: Dirichlet(1/2) posterior with an exact `p_worse` for
  pass-or-fail metrics, sign-flip permutation test with an approximate t interval for
  graded metrics ([0016](docs/decisions/0016-graded-sign-flip.md)); the reported change
  is the raw head minus base difference ([0015](docs/decisions/0015-raw-change.md)).
- Verdicts `error`, `fail`, `warn`, `pass` with exit codes 2, 1, 0, 0; `min`, `max`,
  `max_drop`, `max_rise` (for `cost_usd` and `latency_ms`), `min_pass_k` and
  `min_consistency` rules.
- Default `p_threshold` 0.97 ([0014](docs/decisions/0014-p-threshold-0-97.md)) and a Holm
  step-down over every comparison rule, cost and latency included
  ([0017](docs/decisions/0017-holm-in-v0-1.md)).
- Safety results never averaged; unchecked safety cases end as `error`, removed safety
  cases warn ([0022](docs/decisions/0022-unchecked-and-removed-safety-cases.md)).
- No quiet passes ([0028](docs/decisions/0028-no-quiet-passes.md)): a fingerprint glob
  that matches nothing is a config error; the shortcut key covers `python` target and
  `custom` check sources, rubric and calibration files; a dirty tree without globs keys
  the cache on its working-tree state; an unreadable base config is `error`; cases that
  crash only in head, comparison rules that were all skipped, and safety cases demoted in
  head warn; safety trace checks on an empty trace and `must_not_claim` on an absent
  field are unchecked (`allow_empty_trace`, `allow_absent` opt out); `gate.yml` fails on
  events it does not gate; `run` and `audit` with nothing to run exit 2; invariance cases
  of missing sources are counted, and all of them missing is a config error.
- Wilson intervals, `pass^k`, outcome consistency, and the detectable drop in every
  report and in `kasauti power`.

#### Label-free tests and audit

- `kasauti perturb` with `typos`, `casing`, `whitespace`, `field_order`, `distractor`, the
  model-backed `paraphrase` and `language_switch`, and image rotation and compression in
  the extraction pack; suite-level `invariance` block
  ([0024](docs/decisions/0024-invariance-block.md)).
- `kasauti audit`: do-nothing targets (`empty`, `echo`, `constant`) and output mutators,
  with a kill rate per check.

#### Packs

- Task packs `extraction` (with `gstin_valid`), `classification`, `generation` and
  `agent`, each with a template suite for `kasauti init --pack`; third-party packs load
  through entry points.

#### Report and command line

- Markdown and JSON reports; one sticky pull-request comment per suite; job summary.
  Case inputs and outputs are hidden unless `--show-inputs` is given.
- Commands `init`, `validate`, `run`, `compare`, `gate`, `report`, `ci`, `perturb`,
  `power`, `judge calibrate`, `audit` and `comment`.

#### CI, release and repository

- Composite GitHub Action and reusable `gate.yml`: dev split on base and head on pull
  requests, holdout on pushes to `main`, forks replayed from the cache with base rules
  ([0019](docs/decisions/0019-trust-model-forks-advisory.md),
  [0021](docs/decisions/0021-replay-rules-from-base.md)); the comment is posted by a
  separate step that alone holds `GITHUB_TOKEN`
  ([0020](docs/decisions/0020-comment-token-separate-step.md)).
- `selftest.yml`, `release.yml` with PyPI trusted publishing, provenance and SBOM
  attestations; CodeQL, dependency review, secret scanning and Scorecard workflows;
  `SECURITY.md` with the trust model.
- Public surface listed in `docs/public-api.md` and locked by
  `docs/public-api.lock.json`; OpenTelemetry mapping of trace events in `kasauti.otel`.

#### Study, example and docs

- Gate simulation study (`python -m sim.study`) with results in `sim/results.md`.
- `examples/invoice-extraction`: synthetic bills, committed cache, three planted faults.
- `docs/adopt.md`, `docs/ci.md`, three adoption notes in `docs/adoption/`, a video
  outline, and 28 decision records.

### Known limits

- Pass-or-fail metrics are the only kind the simulation study measured. Even there,
  `1 - P(worse)` is a posterior tail probability read as a p-value; the 0.97 default is
  set from measured false-block rates, not from a theorem.
- Graded metrics, clusters, repeated trials and judge-scored metrics are not covered by
  the study. The graded t interval is approximate.
- Small suites see only large drops. At 30 and 50 cases a `max_drop` of 0.05 never
  changes a decision on the study's grid. At 30 cases a true drop of 0.05 with no
  tolerance is blocked in only 0.0921 to 0.1143 of runs; the demo suite's detectable drop
  is 0.270 for an unchanged pass-or-fail metric on 30 units.
- `p_threshold` does not control drops inside the tolerance: at 0.97 a real drop of 0.02
  under a `max_drop` of 0.03 is blocked in up to 0.1996 of runs (n=300), and a drop
  exactly at the tolerance in up to 0.4649.
- A suite whose real no-change discordance is above 0.20 is outside the study's grid.
- Nothing has run on real product data yet: the FoodBooks and tdscheck results are empty.
- The Action has not run on GitHub, and Kasauti is not on PyPI.
- `items_match` is quadratic in items per case (about 1 s per case at 100 items), and
  `kasauti ci` runs base and head at the same time, so target concurrency during `ci`
  can reach twice the suite's setting.
