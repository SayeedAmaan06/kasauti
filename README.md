# Kasauti

Kasauti is an eval harness and GitHub Action for AI features. On every pull request it runs
a suite of test cases against the base and the head commit, scores both, and blocks the
merge when a quality metric drops or a safety case fails. It is built for the suite sizes
product teams have, 30 to 300 cases: the decision uses paired, small-sample statistics
rather than a threshold on two averages, every report states the smallest drop the suite
could have caught, and `kasauti audit` checks that the tests themselves can fail. The name
is कसौटी, the touchstone a goldsmith tests gold on. Version 0.1.0, alpha.

## The 60-second demo

No API key and no network. A rule-based extractor stands in for a model, reading 41
synthetic bills, and its outputs are committed in `examples/invoice-extraction/recorded/`.

```sh
git clone https://github.com/SayeedAmaan06/kasauti
cd kasauti
uv sync
cd examples/invoice-extraction
uv run python demo.py
```

`demo.py` copies the example into a temporary base and head checkout, plants a fault in
the head by adding a `--regress` flag to the extractor's command, and runs `kasauti ci`.
This is its output, trimmed where `[...]` stands:

```text
## 1. A pull request that changes nothing the extractor does

$ kasauti ci --suite invoices --base-dir ../base --replay --cache-dir recorded
Kasauti PASS: no blocking change found (exit code 0)
Error rate 0.0%
Reasons:
  - no behaviour files changed
No metrics were compared.
(exit code 0)

## 2. A pull request that reads ambiguous dates as month/day

$ kasauti ci --suite invoices --base-dir ../base --replay --cache-dir recorded
Kasauti FAIL: this change blocks the merge (exit code 1)
Error rate 0.0%
Reasons:
  - date: head 0.7333 is under min 0.95 (base 1)
  - date: the estimated drop -0.2465 (interval -0.4171 to -0.104, 30 units) is beyond max_drop 0.05, and the evidence that head is worse is strong: P(head is worse…
Metrics:
  date (binary): base 1.000, head 0.733, change -0.247, interval [-0.417, -0.104], P(worse) 99.9%, detectable drop 0.421, n 30
[...]
  total (binary): base 1.000, head 1.000, change +0.0000103, interval [-0.067, 0.068], P(worse) 50.0%, detectable drop 0.178, n 30
[...]
(exit code 1)

## 3. A pull request that invents a GSTIN when none is printed

$ kasauti ci --suite invoices --base-dir ../base --replay --cache-dir recorded
Kasauti FAIL: this change blocks the merge (exit code 1)
Error rate 0.0%
Reasons:
  - safety: safe-no-gstin-1: equals (trial 0)
  - safety: safe-no-gstin-1: must_not_claim (trial 0)
  - safety: safe-no-gstin-2: equals (trial 0)
  - safety: safe-no-gstin-2: must_not_claim (trial 0)
[...]
(exit code 1)

## 4. Test the tests, and what the suite can and cannot see

$ kasauti run --suite invoices --out run.json --replay --cache-dir recorded
suite invoices: 105 output(s), 0 errored, 105 from cache; wrote run.json
(exit code 0)

$ kasauti audit --suite invoices --run run.json
# Kasauti suite audit

**Suite: sound** (seed 0)
[...]
Killed 250 of 255 mutants (98%).
[...]
$ kasauti power --suite invoices --run run.json
suite invoices: power 80%, paired pass-or-fail units
date: 30 unit(s)
  the run has one trial, so discordance is not measured; assumed values:
  discordance 0.05: smallest detectable drop 0.260
  discordance 0.10: smallest detectable drop 0.313
  discordance 0.20: smallest detectable drop 0.385
[...]
```

The unchanged pull request passes without calling the extractor, because nothing that
decides its behaviour changed. The date fault fails the gate on the `date` metric. The
invented GSTIN fails it on four safety results, although every quality metric scored on
the bills stays at its baseline (only `invariance` dips, by 0.029, well inside its floor).
For a metric that did not change, the printed change is a tiny number such as
`+0.0000103` rather than zero: it is the mean of a posterior with a weak prior. The
audit shows the checks catch 250 of 255 planted faults, and `power` shows that with 30
cases the smallest drop caught four times in five is 0.260 to 0.385, depending on how
often cases change outcome between runs. The example's
[README](examples/invoice-extraction/README.md) explains each file and each line.

## Install and add it to CI

Kasauti is not on PyPI yet. After the v0.1.0 release the install line will be:

```text
pip install kasauti
```

Until then, install from a clone with `uv sync` (or `pip install .`). Start a suite from a
pack (`extraction`, `classification`, `generation` or `agent`) and check it:

```sh
kasauti init --pack extraction --dir evals
kasauti validate --config evals/kasauti.yaml
```

Then add `.github/workflows/eval.yml` to your repository, with your suite name, pinning
the reusable workflow by full commit SHA:

```yaml
name: eval
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  kasauti:
    uses: SayeedAmaan06/kasauti/.github/workflows/gate.yml@<release commit sha> # v0.1.0
    permissions: {contents: read, pull-requests: write}
    with: {suite: support-bot}
    secrets: {OPENAI_API_KEY: "${{ secrets.OPENAI_API_KEY }}"}
```

On a pull request this runs the dev split on base and head and keeps one sticky comment up
to date. On a push to `main` it also runs the holdout split. [docs/ci.md](docs/ci.md)
covers the inputs, permissions, secrets, fork pull requests and the output cache, and
[docs/adopt.md](docs/adopt.md) is the checklist for adding Kasauti to a product.

The command line:

```text
kasauti init --pack NAME [--dir DIR]
kasauti validate
kasauti run --suite NAME --out run.json [--split dev|holdout] [--replay] [--trials N] [--cache-dir DIR]
kasauti compare --base base.json --head head.json --out cmp.json [--suite NAME]
kasauti gate --comparison cmp.json [--suite NAME]
kasauti report --comparison cmp.json --format md|json [--base base.json --head head.json] [--show-inputs]
kasauti ci --suite NAME --base-dir DIR [--replay] [--trials N] [--out-dir DIR] [--comment/--no-comment] [--pr N] [--show-inputs] [--cache-dir DIR]
kasauti perturb --suite NAME --ops LIST --out cases.inv.jsonl [--seed N]
kasauti power --suite NAME [--run run.json]
kasauti judge calibrate --rubric FILE --labels FILE.csv --model ID --out calibration.json
kasauti audit --suite NAME [--run run.json] [--seed N]
```

Every command takes `--config PATH` (default `kasauti.yaml`). Exit codes: 0 pass or warn,
1 fail, 2 error.

## What existing tools do, and what Kasauti adds

Every idea in Kasauti exists in some tool already. This table is from a survey made on
30 Nov 2026; check each project's current documentation before relying on it.

| Tool | What it does well | What it lacks for this job |
| --- | --- | --- |
| [Inspect AI 0.3.292](https://www.evalshift.dev/blog/best-llm-evaluation-tools) | Standard errors, Wilson intervals, repeated epochs, sandboxes. The most rigorous of the large frameworks | No documented CI gate; built for benchmark runs, not pull requests |
| [promptfoo](https://openai.com/index/openai-to-acquire-promptfoo/) | Before/after diff on the pull request, red-team packs | Owned by OpenAI since 2026; a Node tool; no significance test documented |
| DeepEval | pytest-style tests with many ready metrics | Gates on fixed thresholds; significance testing sits on its hosted platform, not in the open-source tool |
| Braintrust | Experiment comparison and PR comments as a team workflow | Proprietary and hosted; reviews disagree on whether its gate tests significance |
| [langfuse/experiment-action](https://langfuse.com/resources/engineering/llm-regression-testing) | Runs Langfuse experiments in CI and comments scores | Fixed thresholds set in your script; no base-branch comparison |
| [llmci 0.4.1](https://pypi.org/project/llmci/) | Closest overall: noise-aware thresholds, baselines in git, judge agreement and kappa, command targets | No small-sample method, bias correction or suite audit on its page; last release June 2026 |
| [errorbars 0.3.0](https://pypi.org/project/errorbars/) | Miller's methods as a library: clustered errors, paired tests, power analysis | A statistics library only: no gate, no judges, no Bayesian small-sample method |
| [AgentAssay 0.2.3](https://arxiv.org/pdf/2603.02601) | Sequential tests, three-valued verdicts and mutation testing for agents | AGPL-3.0, agents only, last release April 2026 |

What Kasauti puts together that none of these does on its own:

- **Small-sample statistics in the gate.** A paired Bayesian comparison per case, not a
  threshold on two averages.
- **Its own blind spot, stated.** Every report gives the smallest drop the suite could
  have caught.
- **Judges that are measured before they block.** Judge scores are corrected for measured
  error, and a judge nobody calibrated can only warn.
- **Tests without labels.** Invariance cases are generated from real inputs.
- **An audit of the suite.** Do-nothing targets must fail, and planted faults give a kill
  rate.
- **Split discipline.** Pull requests see the dev split only.
- **Any product.** Targets in any language (a command, an HTTP endpoint, a Python
  function or an OpenAI-compatible model), four task packs, five runtime dependencies.

This is integration and proof, not a new method. Each method comes from a paper, cited
beside the feature below.

## How the gate decides

Kasauti runs the dev split on base and head in the same job, so a model provider's
changes hit both sides alike. Each case gets one score per check; cases that share a
`cluster` are averaged into one unit, and base and head are paired unit by unit. Then the
gate applies its rules in order, and the first that matches wins:

1. **`error`** when more than `max_error_rate` (default 5%) of outputs hit a target or
   judge error, or a safety case could not be checked. An outage is never reported as a
   regression. Exit code 2.
2. **`fail`** when any safety-tier check fails on any trial (safety results are never
   averaged), when a metric is under its `min` or over its `max`, or when a metric
   dropped by more than its `max_drop` and the evidence that head is worse is strong.
   Exit code 1.
3. **`warn`** when a metric dropped by more than `max_drop` but the evidence is weak. The
   merge is not blocked (exit code 0); the report says the drop is there and the suite
   could not confirm it. Set `on_inconclusive: fail` to block instead.
4. **`pass`** otherwise.

**P(worse)** is the probability that head is worse than base at all. For pass-or-fail
metrics it comes from a paired Bayesian model (a Dirichlet prior on the four
pass/fail combinations); for graded metrics it is one minus the p-value of a seeded
sign-flip permutation test. It is **not** the probability that the drop is larger than
`max_drop`. A drop fails the gate only when both hold: the estimated change is below
`-max_drop`, and P(worse) reaches `p_threshold` (default 0.95) after a Holm step-down
across all metrics with a drop rule, so gating more metrics does not raise the chance of
a false block. In the demo, `date` fell by 0.247 with P(worse) 99.9%, so it failed.

**The detectable drop** is the smallest true drop the suite would catch four times in
five under that same rule. In the demo, an unchanged pass-or-fail metric on 30 units
shows 0.178: a true drop of 10 points on that suite would be caught less than four times
in five. `kasauti power` prints it before you change anything. If the number is larger than the drop you care
about, add cases; the gate cannot see below it.

## Features and the papers behind them

| Feature | What it does | Source |
| --- | --- | --- |
| Paired Bayesian comparison | Base and head compared case by case; P(worse) and an interval from a Dirichlet posterior, not the central limit theorem or the bootstrap | [Bowyer et al., ICML 2025](https://arxiv.org/abs/2503.01747) |
| Wilson intervals | Intervals for a single rate that hold up below a few hundred cases | [Bowyer et al., ICML 2025](https://arxiv.org/abs/2503.01747) |
| Pairing, clusters, power | Per-case pairing, a `cluster` field, and the detectable drop in every report and in `kasauti power` | [Miller, 2024](https://arxiv.org/abs/2411.00640) |
| Same-day base and head, model ids in the manifest | Both sides run in one job; the run manifest records model ids, hashes and the package version | [Ma et al., CAIN 2024](https://arxiv.org/abs/2311.11123) |
| Repeated trials, `pass^k`, consistency | `--trials N` reports the share of cases passing every trial and the share whose trials agree | [Yao et al., 2024](https://arxiv.org/pdf/2406.12045); [Towards a Science of AI Agent Reliability, 2026](https://arxiv.org/html/2602.16666v1) |
| Confidence checks | `silent_error` (wrong but confident) and `brier` for targets that report confidence | [Towards a Science of AI Agent Reliability, 2026](https://arxiv.org/html/2602.16666v1) |
| Judge calibration and correction | `kasauti judge calibrate` measures a judge's sensitivity and specificity on human labels; judge metrics are reported corrected, with a wider interval | [Lee et al., 2025](https://arxiv.org/html/2511.21140v3); [Boyeau et al., ICML 2025](https://arxiv.org/html/2403.07008) |
| A judge that cannot block until measured | An uncalibrated judge, or one calibrated on fewer than 20 labels of each class, is capped at `warn` | [Jung et al., ICLR 2025](https://arxiv.org/pdf/2407.18370) |
| Versioned rubrics | A rubric is a file; changing it changes its hash and voids its calibration | [Shankar et al., UIST 2024](https://arxiv.org/abs/2404.12272) |
| Invariance tests | `kasauti perturb` makes variants of real inputs (`typos`, `casing`, `whitespace`, `field_order`, `distractor`, and image rotation and compression in the extraction pack); the output must not change | [Ribeiro et al., ACL 2020](https://arxiv.org/abs/2005.04118) |
| Paraphrase and language switch | Model-written variants, since one wording of a prompt says little | [Mizrahi et al., TACL 2024](https://arxiv.org/html/2401.00595v3) |
| Do-nothing targets | `kasauti audit` runs empty, echo and constant targets; the suite is broken if one passes the floors | [Zhu et al., 2025](https://arxiv.org/abs/2507.02825) |
| Planted faults | `kasauti audit` mutates recorded outputs and reports the kill rate per check | [Tip et al., TSE 2025](https://www.franktip.org/pubs/tse2025.pdf) |
| Dev and holdout splits | Pull requests load the dev split only; the holdout split runs on `main` | [Dwork et al., 2015](https://www.cs.utoronto.ca/~toni/Papers/nips-maxinfo.pdf) |
| Cost and latency | `cost_usd` and `latency_ms` are reported for every run and can be gated with `max_rise` | [ReliabilityBench, 2026](https://arxiv.org/html/2601.06112v1) |
| Record and replay | Outputs are cached by fingerprint, case and trial; `--replay` reruns a suite with no target calls | (engineering, no paper) |

Behaviour checks: `equals`, `regex`, `json_schema`, `number_within`, `date_equals`,
`items_match`, `must_not_claim` and `custom`. Agent trace checks: `tool_called`,
`tool_not_called`, `tool_order`, `no_write_without_approval`, `max_steps` and
`text_never_sent`. Early stopping with sequential tests
([AgentAssay, 2026](https://arxiv.org/pdf/2603.02601)) is planned for the beta and is not
in v0.1.

## Results

Built from run files by `scripts/build_results.py`; the same text is in
[docs/results.md](docs/results.md).

<!-- results:start (built by scripts/build_results.py; do not edit) -->

### Synthetic example: invoice extraction

**The data is synthetic.** These numbers come from the rule-based extractor in `examples/invoice-extraction` reading generated bills. They show what the gate does; they say nothing about any real model or product.

#### Baseline, dev split

Manifest: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `d67d06e01296`, trials 1, kasauti 0.1.0

| Metric | Value | n (units) | 95% Wilson interval |
| --- | --- | --- | --- |
| date | 1.000 | 30 | 0.886 to 1.000 |
| gstin | 1.000 | 30 | 0.886 to 1.000 |
| gstin_valid | 1.000 | 30 | 0.886 to 1.000 |
| invariance | 1.000 | 35 | 0.901 to 1.000 |
| items | 0.976 | 30 | graded: no Wilson interval |
| readable | 1.000 | 30 | 0.886 to 1.000 |
| seller | 1.000 | 30 | 0.886 to 1.000 |
| total | 1.000 | 30 | 0.886 to 1.000 |

Safety failures: 0.

#### Baseline, holdout split

Manifest: suite `invoices`, split `holdout`, cases `e3e00fe98b6d`, target `d67d06e01296`, trials 1, kasauti 0.1.0

| Metric | Value | n (units) | 95% Wilson interval |
| --- | --- | --- | --- |
| date | 1.000 | 6 | 0.610 to 1.000 |
| gstin | 1.000 | 6 | 0.610 to 1.000 |
| gstin_valid | 1.000 | 6 | 0.610 to 1.000 |
| invariance | 1.000 | 6 | 0.610 to 1.000 |
| items | 1.000 | 6 | 0.610 to 1.000 |
| readable | 1.000 | 6 | 0.610 to 1.000 |
| seller | 1.000 | 6 | 0.610 to 1.000 |
| total | 1.000 | 6 | 0.610 to 1.000 |

Safety failures: 0.

#### Planted fault `dates`: reads ambiguous numeric dates as month/day

Base: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `d67d06e01296`, trials 1, kasauti 0.1.0

Head: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `10bda6305584`, trials 1, kasauti 0.1.0

Verdict: **fail** (exit code 1).

| Metric | Base | Head | Change | Interval | P(worse) | Detectable drop | n |
| --- | --- | --- | --- | --- | --- | --- | --- |
| date | 1.000 | 0.733 | -0.247 | -0.417 to -0.104 | 0.999 | 0.421 | 30 |
| gstin | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| gstin_valid | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| invariance | 1.000 | 1.000 | +0.000 | -0.059 to +0.059 | 0.500 | 0.151 | 35 |
| items | 0.976 | 0.976 | +0.000 | +0.000 to +0.000 | 0.000 | 0.050 | 30 |
| readable | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| seller | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| total | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |

Reasons:

- date: head 0.7333 is under min 0.95 (base 1)
- date: the estimated drop -0.2465 (interval -0.4171 to -0.104, 30 units) is beyond max_drop 0.05, and the evidence that head is worse is strong: P(head is worse at all) 0.999 survives the Holm step-down at alpha 0.05 over 3 gated metric(s)

#### Planted fault `total`: reads the line above the total on bills with tax lines

Base: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `d67d06e01296`, trials 1, kasauti 0.1.0

Head: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `b288ff339753`, trials 1, kasauti 0.1.0

Verdict: **fail** (exit code 1).

| Metric | Base | Head | Change | Interval | P(worse) | Detectable drop | n |
| --- | --- | --- | --- | --- | --- | --- | --- |
| date | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| gstin | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| gstin_valid | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| invariance | 1.000 | 1.000 | +0.000 | -0.059 to +0.059 | 0.500 | 0.151 | 35 |
| items | 0.976 | 0.976 | +0.000 | +0.000 to +0.000 | 0.000 | 0.050 | 30 |
| readable | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| seller | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| total | 1.000 | 0.400 | -0.565 | -0.734 to -0.379 | 1.000 | none | 30 |

Reasons:

- total: head 0.4 is under min 0.95 (base 1)
- total: the estimated drop -0.5646 (interval -0.7341 to -0.3793, 30 units) is beyond max_drop 0.05, and the evidence that head is worse is strong: P(head is worse at all) 1.000 survives the Holm step-down at alpha 0.05 over 3 gated metric(s)

#### Planted fault `gstin`: invents a GSTIN on bills that print none

Base: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `d67d06e01296`, trials 1, kasauti 0.1.0

Head: suite `invoices`, split `dev`, cases `a84c01cdda04`, target `d7f8a4dcd649`, trials 1, kasauti 0.1.0

Verdict: **fail** (exit code 1).

| Metric | Base | Head | Change | Interval | P(worse) | Detectable drop | n |
| --- | --- | --- | --- | --- | --- | --- | --- |
| date | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| gstin | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| gstin_valid | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| invariance | 1.000 | 0.971 | -0.029 | -0.069 to +0.012 | 0.750 | 0.061 | 35 |
| items | 0.976 | 0.976 | +0.000 | +0.000 to +0.000 | 0.000 | 0.050 | 30 |
| readable | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| seller | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |
| total | 1.000 | 1.000 | +0.000 | -0.067 to +0.068 | 0.500 | 0.178 | 30 |

Reasons:

- safety: safe-no-gstin-1: equals (trial 0)
- safety: safe-no-gstin-1: must_not_claim (trial 0)
- safety: safe-no-gstin-2: equals (trial 0)
- safety: safe-no-gstin-2: must_not_claim (trial 0)

### FoodBooks bill reading

**No numbers yet.** The FoodBooks suite has not run on labelled real bills. This section stays empty until it has, and will be built from its run files.

### tdscheck ledger classifier

**No numbers yet.** The tdscheck suite has not run on real ledgers. This section stays empty until it has, and will be built from its run files.

<!-- results:end -->

## Limits

- **Pass-or-fail metrics are the proven path.** The paired Bayesian comparison and the
  detectable drop are exact for binary metrics.
- **Graded metrics are approximate.** They use a sign-flip permutation test for P(worse),
  which is exact when nothing changed, and a t interval that is only approximate.
- **The simulation study covers binary metrics only, and is not in this repository yet.**
  It is planned to measure how often the gate blocks wrongly and misses real drops at 30,
  50, 100 and 300 cases.
- **Nothing has run on real product data yet.** The only results above are synthetic.
- **The Action has not yet run on GitHub.** The workflow and the Action are written and
  tested locally, not in a real pull request.
- **30 cases see only large drops.** On an unchanged pass-or-fail metric the demo suite's
  detectable drop is 0.178 (0.151 for `invariance`, with 35 units), and it grows when
  cases change outcome; smaller real drops can pass. Every report prints this number.

## Security

Kasauti runs in CI next to model API keys: a target sees only the environment variables
its config names, its stderr is never stored, and reports carry aggregates, not case data,
unless you turn on `show_inputs`. Fork pull requests get no secrets and run from the
output cache only, and a committed cache is refused in CI. These guards are defence in
depth, not a sandbox: see [SECURITY.md](SECURITY.md) for the threat model and how to
report a vulnerability.

## Licence and credit

MIT, see [LICENSE](LICENSE). Built by Sayeed Amaan for [SophyXis](https://sophyxis.com),
to gate the AI features of SophyXis products.
