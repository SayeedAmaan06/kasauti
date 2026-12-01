# Rules for agents building Kasauti

Read this file, then your brief in `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`
(the row with your agent id), then `src/kasauti/models.py` and `src/kasauti/protocols.py`.
Where this file and the plan disagree, this file wins: it is the newer decision.

## Working rules

- **One writer per file.** You write only the paths listed for your id below, plus
  `tests/<your area>/`. Never edit `pyproject.toml`, `AGENTS.md`, `models.py`,
  `protocols.py`, `util.py`, anything in `fixtures/`, or any `__init__.py`. Every
  `__init__.py` stays empty: import from the module that defines the name.
- **Contract changes go through the lead.** If you need a new field, dependency or
  shared helper, carry on with a private shim in your own files and put a line starting
  `CONTRACT-REQUEST:` in your final report.
- **Test first.** Write the failing test, watch it fail, then write the code.
- **Done means all of this passes in your worktree:**
  `uv sync`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`,
  `uv run pytest tests/<your area>` and `uv run pytest tests/contracts`.
  Coverage of your own modules is 80% or higher (`--cov=kasauti.<module>`).
- **Commit on your worktree's branch**, one conventional commit (`feat: ...`). Do not
  push, do not merge, do not switch branches, do not touch other worktrees.
- **Final report:** branch name (`git branch --show-current`), commit sha, files written,
  number of tests, each plan test and where it lives, any `CONTRACT-REQUEST`, and anything
  you could not finish or verify. Say plainly what failed.

## Code rules

- Python 3.11+, fully typed, `mypy --strict` clean. No `Any` where a real type is known.
- Five runtime dependencies: pydantic, PyYAML, jsonschema, typer, httpx. No numpy, no scipy.
  Pillow only inside `kasauti[image]` code paths, imported lazily.
- Models are frozen. Never mutate: build a copy with `model_copy(update=...)`.
- Functions under 50 lines, files under 400 lines (800 is the hard ceiling), nesting under 4.
- No network in unit tests: use `httpx.MockTransport` or a fake `ModelClient`.
- Every random choice takes a seed or a `random.Random`. Same seed, same result.
- No secret, case input or model output in logs or exception text. Use
  `logging.getLogger("kasauti.<module>")`; never `print` outside the CLI.
- Money is integer paise or `Decimal`, never compared as floats.
- The dev machine is Windows and CI runs Windows, macOS and Linux. Open every file with
  `encoding="utf-8"`, write with `newline="\n"`, build paths with `pathlib`, and start
  child processes with `sys.executable` in tests.
- Handle errors explicitly. Never swallow one silently.

## Module map: who owns what, and the import path others use

| Id | Owns | Public names |
| --- | --- | --- |
| lead | `models.py` `protocols.py` `util.py` `fixtures/` `pyproject.toml` | the contracts |
| W0b | `scripts/` `schemas/` `docs/public-api.md` `docs/decisions/` `SECURITY.md` `otel.py` `.github/` (except `gate.yml`, `release.yml`) | `kasauti.otel.to_otel(event) -> dict[str, Any]` |
| A1 | `config.py` `loader.py` | `kasauti.config.load_config`, `kasauti.loader.{load_cases, cases_hash, fingerprint}` |
| A2 | `targets/` `runner.py` `cache.py` | `kasauti.targets.factory.make_target`, `kasauti.runner.run_suite`, `kasauti.cache.{Cache, cache_key}` |
| A3 | `checks/` | `kasauti.checks.registry.{build_check, CHECKS}`, `kasauti.checks.scoring.score_outputs`, `kasauti.checks.text.normalize_text`, `kasauti.checks.items.assign` |
| A4 | `clients/` `judge/` | `kasauti.clients.openai_compat.OpenAICompatClient`, `kasauti.judge.rubric.{Rubric, load_rubric, rubric_hash}`, `kasauti.judge.check.JudgeCheck`, `kasauti.judge.calibration.{calibrate, corrected, judge_can_block}` |
| A5 | `stats/` | `kasauti.stats.intervals.wilson`, `kasauti.stats.paired.{Paired, paired_binary, paired_graded}`, `kasauti.stats.power.detectable_drop`, `kasauti.stats.reliability.pass_k`, `kasauti.stats.multiple.holm_reject` |
| A6 | `compare.py` `gate.py` | `kasauti.compare.compare`, `kasauti.gate.decide` |
| A7 | `report/` `github.py` | `kasauti.report.markdown.render_markdown`, `kasauti.report.json_report.render_json`, `kasauti.github.{upsert_comment, write_step_summary}` |
| A8 | `perturb/` | `kasauti.perturb.generate.generate`, `kasauti.perturb.invariance.score_invariance`, `kasauti.perturb.operators.OPERATORS` |
| B1 | `cli.py` `pipeline.py` `tests/e2e/` | `kasauti.cli.app`, `kasauti.pipeline.{run_once, run_ci}` |
| B2 | `audit/` | `kasauti.audit.runner.audit`, `kasauti.audit.mutators.MUTATORS`, `kasauti.audit.null_targets.NULL_TARGETS` |
| B3 | `action.yml` `.github/workflows/{gate,release,selftest}.yml` | the Action |
| B4 | `packs/` | `kasauti.packs.registry.{load_packs, get_pack}`, `kasauti.packs.<name>.pack.PACK` |
| B5 | `sim/` | `python -m sim.study` |

Signatures are in your plan row. Additions the plan does not list:

- `score_outputs(cases: list[Case], outputs: list[CaseOutput], checks: list[Check]) -> list[CaseScore]` (async, A3).
- `holm_reject(p_values: list[float], alpha: float = 0.05) -> list[bool]` (A5): Holm step-down;
  element `i` is True when hypothesis `i` is rejected.
- `Cache(root: Path)` with `get(key) -> CaseOutput | None` and `put(key, out) -> None` (A2).
  Files live under `.kasauti/cache/`.
- `Calibration` is defined in `models.py`, not in `judge/`.
- `render_json(cmp, verdict, manifests) -> str` (A7).

## Shared conventions

**Paths.** Every relative path in `kasauti.yaml` is relative to the directory holding it.

**Target I/O.** A `command` target gets the case `input` as JSON on stdin and prints one JSON
value on stdout. `http` POSTs the input as JSON and reads a JSON body. `python` calls
`module:function(input)`, sync or async. `openai` reads `input["prompt"]` or
`input["messages"]` and returns `{"text": ...}` with one `llm_call` trace event.
An object output may carry a reserved key `_kasauti` holding `{"trace": [...], "cost_usd": 0.0}`;
the runner moves it into `CaseOutput.trace` and `CaseOutput.cost_usd` and removes it from `output`.

**Errors.** `Target.call` never raises. A failure is `CaseOutput.error` with `output=None`.
An errored output is not scored: its `CaseScore.results` is `[]`. A check that itself
breaks (judge outage, bad rubric) returns `CheckResult.error` with `passed=False`.

**Which checks run on a case.** `Check.applies(case)` is False when the check has `tags`
and the case carries none of them, or when the check compares against `case.expected`
and its `field` is absent there. Non-applicable checks produce no `CheckResult`.

**Field paths.** `field` is a dotted path read with `kasauti.util.get_path`.
A field absent from the output scores 0 with a detail line.

**Derived cases.** A perturbed case has id `<source id>~<operator>` and `derived_from` set.

**Metric aggregation** (A6, A7, B2 and B5 must agree on this):

1. Only `quality`-tier scores feed metrics. Safety-tier results are never averaged.
2. Drop results with `error` set and outputs with `error` set.
3. Per case and metric: the mean of `score` over that metric's results, over all trials.
4. Cases sharing a `cluster` are averaged into one unit; a case with no cluster is its own unit.
5. A metric is `binary` when every unit value on both sides is exactly 0.0 or 1.0, and
   `graded` otherwise. Binary uses `paired_binary`; graded uses `paired_graded`.
6. Comparison runs over units present in both runs. Case ids only in head are `added`,
   only in base are `removed`.
7. `delta` is head minus base. `p_worse` is the probability that head is worse: lower for
   ordinary metrics, higher for `cost_usd` and `latency_ms` (see `models.LOWER_IS_BETTER`).
8. `cost_usd` and `latency_ms` are derived from the outputs (per-case mean over trials) and
   are always `graded`.
9. `pass_k` is the share of head cases whose every trial passed every result of the metric.
   It is `None` when `trials` is 1.

**Safety.** Any `safety`-tier `CheckResult` with `passed=False` in the head run, on any
trial, is a safety failure, listed as `<case id>: <check> (trial <n>)`.

**Error rate.** Outputs with `error`, plus case-trials with any `CheckResult.error`, over
all outputs. `Comparison.error_rate` is the larger of the base and head rates.

**Gate order.** `error`, then `fail`, then `warn`, then `pass`: the first rule that matches
wins. The drop rule uses the Holm step-down over all gated quality metrics, with
`p = 1 - p_worse` and `alpha = 1 - gate.p_threshold`. Safety, `min`, `max` and the error
rule are outside the step-down. A judge-scored metric whose judge cannot block is capped
at `warn`.

**Exit codes.** 0 pass or warn, 1 fail, 2 error (`models.EXIT_*`).

## Wave 2 additions

**Manifest keys.** `RunManifest.models["target"]` is the target's model id when known.
For a judge-scored metric `m`: `judge_metrics` contains `m`, `rubric_hashes[m]` is the
rubric hash, `models["judge:m"]` is the judge model, and `calibrations[m]` is present only
when a calibration file was supplied and its `threshold` equals the check's threshold.
`RunResult.clusters` maps case id to cluster for cases that declare one.

**Lead decisions on Wave 1 requests.** `Calibration.threshold` exists;
`judge_can_block(cal, rubric_hash, model, *, threshold=1.0)` also needs at least 25 labels
of each class. `run_suite` refuses a cache with an empty fingerprint. `Cache(root)` stores
under `root/.kasauti/cache/`; `root` is the directory holding `kasauti.yaml`.

**The command line (frozen: the Action is written against it).** Every command takes
`--config PATH` (default `kasauti.yaml` in the working directory).

```
kasauti init --pack NAME [--dir DIR]
kasauti validate
kasauti run --suite NAME --out run.json [--split dev|holdout] [--replay] [--trials N]
kasauti compare --base base.json --head head.json --out cmp.json [--suite NAME]
kasauti gate --comparison cmp.json [--suite NAME]        # exit 0, 1 or 2
kasauti report --comparison cmp.json --format md|json [--base base.json --head head.json] [--show-inputs]
kasauti ci --suite NAME --base-dir DIR [--replay] [--trials N] [--out-dir DIR] [--comment/--no-comment] [--pr N] [--show-inputs]
kasauti perturb --suite NAME --ops LIST --out cases.inv.jsonl [--seed N]
kasauti power --suite NAME
kasauti judge calibrate --rubric FILE --labels FILE.csv --model ID --out calibration.json
kasauti audit --suite NAME [--run run.json] [--seed N]
```

`kasauti ci` reads the base config from `--base-dir` at the same relative path as
`--config`, runs the dev split on both sides on the same day, writes
`base.json`, `head.json`, `cmp.json`, `report.md` and `report.json` to `--out-dir`
(default `.kasauti/out`), appends the report to the job summary, and with `--comment`
upserts the sticky PR comment using `GITHUB_REPOSITORY`, `GITHUB_TOKEN` and `--pr`.
Equal fingerprints on both sides end as `pass` with "no behaviour files changed" and make
no target calls. A base checkout with no suite of that name runs head only: floors and
safety apply, the comparison is skipped and the report says why. Pull requests never load
holdout cases. Exit codes: 0 pass or warn, 1 fail, 2 error.

## Decisions after the Wave 1 review (these override anything above)

**Trust model.** A same-repository pull request can edit `kasauti.yaml`, the cases, the
target code and the workflow itself, so its author is trusted with the job's secrets, as in
any CI that runs pull-request code. Fork pull requests get no secrets and run from the
cache only. Kasauti's guards are defence in depth, not a sandbox, and `SECURITY.md` says so.
`python` targets and `custom` checks run in the Kasauti process with its full environment.

**Contract changes (already on main).** `TargetSpec` refuses an `api_key_env` that is not in
`env`, the names `GITHUB_TOKEN` and `ACTIONS_*`, and URLs that are not https (loopback
hosts may use http; link-local and metadata hosts are refused): see
`models.check_target_url`. `MetricDelta.low` and `high` are `float | None` and never
infinity; `detectable_drop` is `None` when nothing is detectable; `MetricDelta.consistency`
is new. `SuiteConfig.invariance` (`InvarianceSpec`: `cases`, `fields`, `ops`) and
`SuiteConfig.fingerprint_env` are new. `util.get_path` returns `MISSING` for a malformed index.

**Units.** The unit key of a case is `RunResult.clusters[case_id]` when present, else
`case:<case_id>`. A derived (perturbed) case always has tier `quality` and cluster
`<source cluster>` or `case:<source id>`, so a source and its variants are one unit.

**Trace vocabulary.** For an `llm_call` event, `args` holds what was sent to the model
(`args["messages"]`, and any other request fields) and `text` holds the reply.
`text_never_sent` scans `args` only.

**Judge-scored metrics.** The per-result value that feeds a judge metric is `passed`
(1 or 0), not `score`, because the calibration measures the pass decision.
Check params for the judge check: `rubric` (path), `model`, `base_url`, `api_key_env`,
`threshold` (default 1.0), `calibration` (path to a calibration JSON, optional).

**Reliability.** `pass_k` is called with `k = trials`. `consistency` is the share of head
cases whose trials all agree. Invariance compares derived trial `t` with source trial `t`;
at temperature above 0 read it beside `consistency`.

**The drop rule, stated exactly.** A metric fails on a drop when the point estimate is
beyond the tolerance (`delta < -max_drop`) and the evidence that head is worse at all is
strong (`p_worse >= p_threshold` after the Holm step-down). `p_worse` is not the
probability that the drop exceeds `max_drop`, and no reason string may say it is.
Graded metrics get `p_worse` from a seeded sign-flip permutation test, which is exact when
nothing changed; the t interval is reported as approximate.

**Fingerprint.** The pipeline's fingerprint is the sha256 of: `loader.fingerprint(globs,
root, env)` where `env` holds only the `fingerprint_env` values, the canonical `TargetSpec`
dump without `timeout_s`, `retries` and `concurrency`, and the suite name. The
"no behaviour files changed" shortcut applies only when `fingerprint` globs are non-empty
and the fingerprint, the cases hash, the rubric hashes and the suite's checks, gate and
invariance config are all equal on both sides.

**Cache.** `kasauti run` and `kasauti ci` take `--cache-dir DIR` (default `.kasauti/cache`
under the config directory). Under `GITHUB_ACTIONS=true`, a cache directory holding
git-tracked files is refused with exit code 2.

**Negative checks.** `must_not_claim` passes when its `field` is absent from the output:
nothing was claimed. Every check class declares the params it accepts and rejects the rest
when built, so a typo such as `feild` or `tag` is an error, not a silent default.

**Safety cases nobody checks.** A safety-tier case to which no check applies is a config
error: `kasauti validate` reports it and `kasauti run` exits 2.

## Decisions after the Wave 2 review (these override anything above)

**Fork verdicts are advisory.** A fork pull request runs the fork's own workflow file, so
no code in this repository can make its verdict binding. Maintainers who need a binding
gate enforce it through a required workflow owned by the base repository (a ruleset).
`SECURITY.md` and `docs/ci.md` say this plainly. Inside that limit the code still fails
closed: in replay mode `kasauti ci` takes the cases, checks, invariance block, trials and
gate from the base config, and uses the head only for the files the fingerprint hashes.

**The gate process never holds the comment token.** `kasauti ci` in the Action runs with
`--no-comment`; a separate step runs `kasauti comment --report FILE --suite NAME --pr N`
and is the only step given `GITHUB_TOKEN`. `kasauti ci --comment` stays for local and
non-Action use.

**Command targets.** The `run` line may contain the token `{python}`, replaced at run time
by the interpreter running Kasauti; templates, fixtures and examples use it instead of a
bare `python`. The child gets `PYTHONUTF8=1` and `PYTHONIOENCODING=utf-8`, and its stdin is
ASCII-escaped JSON, so non-ASCII input survives on every OS.

**Change is raw.** `MetricDelta.delta` is head minus base on shared units, exactly. The
posterior or t interval is reported beside it, and the tolerance applies to the raw change.

**Judge blocking needs 25 labels of each class** (not 20) and 50 in total.

**Terminal output is UTF-8.** The CLI reconfigures stdout and stderr to UTF-8 with
replacement, so a non-ASCII case id never crashes a run after the verdict is known.

**One implementation each.** Error rate, unchecked safety cases, detectable drop and
head-only comparison live in `aggregate.py` and `compare.py`; the command line calls them
and carries no copy. `compare(base=None, head, gate)` is the head-only path.

## Decisions after the pre-release review (these override anything above)

Recorded in full in `docs/decisions/0028-no-quiet-passes.md`. In short: a fingerprint glob
that matches no file is a config error in `run` and `ci`; a dirty tree with no fingerprint
globs hashes its working-tree state into the cache key; an unparseable base config is an
error, not "head only"; cases that errored only in head, a comparison rule that could not
run, and a safety case removed or demoted in head each give `warn`; on a safety-tier case
a trace check with an empty trace, and a `must_not_claim` whose field is absent, are
"nothing to check" errors unless the check opts out (`allow_empty_trace`, `allow_absent`);
`kasauti run` and `kasauti audit` exit 2 when nothing ran; the reusable workflow fails on
an event it does not support.
