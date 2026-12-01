# Where v0.1 differs from the plan

The plan is `docs/superpowers/plans/2026-11-30-kasauti-v0.1.md`. During the build, the
lead recorded newer decisions in `AGENTS.md`; where the two disagree, `AGENTS.md` wins.
This page lists each difference once, with the decision record that explains it.

## Built differently

| Plan said | Built | Why | Record |
| --- | --- | --- | --- |
| Fail a drop when `P >= 0.95` (a starting value for the simulation study to set) | `p_threshold` setting, default 0.97 | At 0.95 the study's worst no-change block rates were 0.0664 (one metric) and 0.0702 (suite); at 0.97, 0.0356 and 0.0372 | [0014](decisions/0014-p-threshold-0-97.md) |
| Pass-or-fail `D` is the posterior median; `P` from 20,000 seeded draws | `delta` is the raw head minus base difference on shared units; `P` is an exact closed form | The median is shrunk toward zero and moved with the seed near the tolerance | [0015](decisions/0015-raw-change.md) |
| Graded metrics: a paired Student-t gives `D` and a one-sided `P` | `P` from a seeded sign-flip permutation test; the t interval is reported as approximate | The permutation test is exact when nothing changed, whatever the shape of the differences | [0016](decisions/0016-graded-sign-flip.md) |
| Holm step-down over gated quality metrics, yet "suite-level error control" also listed as beta workstream 5 | Holm in v0.1, over every gated `max_drop` rule and the `cost_usd` and `latency_ms` `max_rise` rules | Without it the study's worst no-change block rate at 0.97 is 0.5139 | [0017](decisions/0017-holm-in-v0-1.md) |
| A judge blocks with at least 50 labels and J of 0.5 or more | Also at least 25 labels of each class; a corrected metric fails only when its corrected interval excludes zero | With 20 labels in a class the corrected interval covered about 0.92; `p_worse` does not include calibration noise | [0018](decisions/0018-judge-blocking-rule.md) |
| Forks get no secrets and run from the cache only | The same, and a fork's verdict is stated to be advisory; same-repository authors are trusted with the job's secrets | A fork runs its own workflow file; a same-repository pull request can edit the config, code and workflow | [0019](decisions/0019-trust-model-forks-advisory.md) |
| One step runs the suite, gates and updates the comment with `GITHUB_TOKEN` | `kasauti ci --no-comment`, then a separate `kasauti comment` step that alone holds the token | Keep the token out of the process that runs pull-request code | [0020](decisions/0020-comment-token-separate-step.md) |
| Fork runs replay from the cache (rules not specified) | Replay takes cases, checks, invariance, trials and gate from the base config | A fork must not loosen its own gate | [0021](decisions/0021-replay-rules-from-base.md) |
| A safety case failing on any trial fails the gate (nothing on unchecked or deleted cases) | Unchecked safety cases end as `error`; removed safety cases warn; a safety case no check applies to is a config error | Otherwise the gate passes without having checked anything | [0022](decisions/0022-unchecked-and-removed-safety-cases.md) |
| `pass^k` and consistency reported beside the mean; calibration error as a confidence check | `min_pass_k` and `min_consistency` floors; `silent_error` and `brier` checks; calibration error is a helper | Reliability should be gateable; binned calibration error is biased upward at small n | [0023](decisions/0023-reliability-floors-calibration-helper.md) |
| `kasauti perturb` and `score_invariance`, with no config key or unit rule | Suite-level `invariance` block; derived cases are quality tier in their source's unit | Run invariance in the same comparison; a source and its variants count once | [0024](decisions/0024-invariance-block.md) |
| `command` target: JSON on stdin and stdout, timeouts, retries (no defaults) | `{python}` token, UTF-8 child I/O, `retries: 2` by default | Same interpreter on every OS, non-ASCII input intact, one flaky call is not an error | [0025](decisions/0025-command-target-defaults.md) |
| Duplicate case ids rejected | Also duplicate YAML keys (config, rubrics) and duplicate JSON keys (case lines) | Loaders keep the last value silently | [0026](decisions/0026-duplicate-keys-refused.md) |
| (not addressed) | HTTP clients ignore proxy and CA variables and `.netrc` | A proxy set in the environment would see the API key | [0027](decisions/0027-http-clients-ignore-proxy-env.md) |

## Promised and not done

| Plan said | State | Why | Record |
| --- | --- | --- | --- |
| C1: FoodBooks bill-reading suite in the FoodBooks repository, its five real pull requests and the README numbers | Not started; README says "No numbers yet" | Needs the owner's checked labels (60 to 80 bills), a `GEMINI_API_KEY` secret and access to the FoodBooks repository | [0013](decisions/0013-foodbooks-placeholder-thresholds.md) |
| C2: tdscheck classifier suite and its numbers | Not started; README says "No numbers yet" | Needs the owner's labels, an API key and access to the tdscheck repository | [0012](decisions/0012-tdscheck-stands-in-for-project-1.md) |
| B4: `gstin_valid` agrees with FoodBooks' `validGstin` on a shared vector file | `gstin_valid` ships in the extraction pack without that comparison | No `validGstin` function exists in the FoodBooks repository | none |
| Publish to PyPI by trusted publishing; run the Action on GitHub | `release.yml` and the Action are written and tested locally only | The repository is not pushed yet | none |
| `KICKOFF.md` to start a cloud lead session | Not written | Not needed: the build ran locally | none |
