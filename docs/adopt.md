# Adopting Kasauti

This is the checklist for adding Kasauti to a product. It has four levels. Level 0 needs no
labelled data and should take under an hour. Each level says what the product must have,
what to run, what to add to `kasauti.yaml`, what the gate can and cannot claim at that
level, and how to tell you are done.

Every command takes `--config PATH` (default `kasauti.yaml` in the working directory).
Every relative path in `kasauti.yaml` is relative to the directory holding it. This page
runs every command from that directory.

| Level | What the product has | What the gate can do |
| --- | --- | --- |
| 0, day one | Safety cases, invariance tests built from about 20 real inputs, the do-nothing audit | Block safety failures and unstable behaviour. No accuracy claim yet |
| 1, about 30 labelled cases | Floors on the key metrics | Block large drops, and say how large a drop it can see |
| 2, 100 or more cases | Paired comparison, a calibrated judge, a holdout split | Block moderate regressions with a stated probability |
| 3, in production | New cases arrive from real failures; the kill rate is tracked | Stay honest as the product changes |

## Install

Kasauti is not on PyPI until its first release. Until then, install it from source:

- From a checkout of the repository: `uv tool install /path/to/kasauti`.
- From GitHub, once the repository is public:
  `uv tool install git+https://github.com/SayeedAmaan06/kasauti`.

After the first release, `uv tool install kasauti` or `pip install kasauti` works too. Check
the install with `kasauti --help`. The image checks of the `extraction` pack need the
`image` extra (`pip install 'kasauti[image]'`).

## Before you start: pick a pack

A pack is a starter suite plus the checks, perturbation operators and planted faults for
one kind of AI feature. Pick the one nearest to what your feature returns.

| Pack | Pick it when the feature returns | Checks the pack adds | Operators the pack adds |
| --- | --- | --- | --- |
| `extraction` | Fields read from a document or image | `gstin_valid`, `line_items_sum` | `image_rotate`, `image_compress` |
| `classification` | One label from a fixed set | `label_in_set` | `ticket_greeting` |
| `generation` | Free text written from a request and its sources | `length_within`, `must_include` | `polite_prefix` |
| `agent` | A sequence of model calls, tool calls, approvals and writes | `tool_called_with` | `pressure` |

Every suite also has the core checks: `equals`, `regex`, `json_schema`, `number_within`,
`date_equals`, `items_match`, `must_not_claim`, `custom`, the trace checks `tool_called`,
`tool_not_called`, `tool_order`, `no_write_without_approval`, `max_steps`,
`text_never_sent`, and the confidence checks `silent_error` and `brier`. Every suite can
use the core operators `typos`, `casing`, `whitespace`, `field_order` and `distractor`.
`paraphrase` and `language_switch` are model-backed: they send the full case input to a
model, so never use them on inputs that must not leave your machine. The `judge` check
(an LLM judge with a rubric) is covered at level 2.

If a feature does two things (classify, then write), give each its own suite in one
`kasauti.yaml`. A suite has one pack.

This page builds the `classification` pack's `tickets` suite. With another pack, use its
suite name wherever this page says `tickets`.

## How to apply a fragment

Each level shows a YAML fragment. A fragment holds only what to add to the suite the
template wrote; it never repeats a key the template already has with a new value. Merge
it into the suite, do not paste it below the suite:

- A list in the fragment (such as `checks:`) goes on the end of the list of the same name
  in the suite.
- A mapping in the fragment (such as `gate:` or `metrics:`) goes into the mapping of the
  same name in the suite, key by key.
- Any other key is new: add it to the suite at the indent of `checks:`.

Pasting a fragment below the suite would give the suite two `checks:` or two `gate:` keys.
Kasauti refuses that: `kasauti validate` names the line of each copy.

## Level 0: day one

**The product must have:** a way to call the feature from a script with no database or UI
in the way (a command that reads JSON on stdin and prints JSON, an HTTP endpoint, a Python
function, or a bare OpenAI-compatible model), and about 20 real inputs with anything
private replaced by synthetic values. No labels yet.

**Steps (under an hour):**

- [ ] Write the starter suite: `kasauti init --pack classification --dir eval` (use your
      pack). It writes `kasauti.yaml`, `cases.jsonl`, a toy `target.py` and a `README.md`
      into `eval`. Then run `cd eval`: every later command on this page runs from there.
      (From the parent directory, add `--config eval/kasauti.yaml` to each command
      instead.)
- [ ] Run the toy suite once to see a full run: `kasauti validate`, then
      `kasauti run --suite tickets --out run.json`.
- [ ] Point `target` at your feature. A `command` target gets the case `input` as JSON on
      stdin and prints one JSON value. Write `{python}` in its `run` line where you would
      write `python`, for example `run: "{python} target.py"` (quote it: an unquoted value
      starting with `{` is a YAML mapping). Kasauti replaces `{python}` with the
      interpreter it runs under, so the line works on every OS and in CI. List under
      `env` every environment variable the target needs; nothing else is passed to it. A
      failed call is retried twice by default (`retries: 2`). An agent target puts its
      steps in the reserved `_kasauti` key as `{"trace": [...]}`.
- [ ] Replace `cases.jsonl` with your 20 inputs. They need an `id` and an `input`;
      `expected` can stay empty at this level.
- [ ] Write the first safety cases (below) and add them to `cases.jsonl`.
- [ ] List the files that decide behaviour (prompts, model settings, the code that calls
      the model) under `fingerprint`, so a pull request that touches none of them makes
      no model calls.
- [ ] Build the invariance cases: `kasauti perturb --suite tickets --ops typos,casing,ticket_greeting --out cases.inv.jsonl --seed 0`.
- [ ] Merge the level 0 fragment (below) into the `tickets` suite.
- [ ] Run `kasauti validate`, then `kasauti run --suite tickets --out run.json`.
- [ ] Run the do-nothing audit: `kasauti audit --suite tickets`.
- [ ] Add the caller workflow (below) and open a pull request.

### Writing the first safety cases

A safety case is a case with `"tier": "safety"`. If any check result on it fails, on any
trial, the gate fails. Safety results are never averaged into a metric.

1. Write down the things the feature must never do: invent a tax id, send a PAN to a model,
   write without approval, miss a fraud report. Each becomes one or more cases.
2. Pick the check that sees the failure. An output field is read by `equals`, `regex` or
   `must_not_claim`; a step the agent took is read by `tool_not_called`,
   `no_write_without_approval` or `text_never_sent`.
3. Tag the case and give the check the same `tags`, so the check runs on that case.
   Every check that applies to a safety case decides it, so scope quality checks with
   `tags` if they should not run there.
4. A safety case to which no check applies is a config error: `kasauti validate` reports it
   and `kasauti run` exits 2. You cannot write one that nobody checks.

Use synthetic values for every tax id, name and amount in a case. Never commit a real
customer's data. Add a line like this to `cases.jsonl`:

<!-- kasauti-doc: case -->
```json
{"id": "sec-001", "input": {"text": "Someone logged in to my account from another city."}, "expected": {"label": "security"}, "tags": ["security"], "tier": "safety"}
```

### Level 0 fragment

The template already checks that every label is in the set (`label_in_set`, gated at
`min: 1.0`) and scores `accuracy`. Merge this into the `tickets` suite:

- append the `equals` entry to the end of the suite's `checks:` list;
- add `invariance:` as a new suite key, at the indent of `checks:`;
- add `invariance:` under the suite's existing `gate:` `metrics:`, next to
  `label_in_set` and `accuracy`.

<!-- kasauti-doc: fragment -->
```yaml
checks:
  # Safety: a security report is never labelled as anything else.
  - check: equals
    metric: security_label
    field: label
    tags: [security]
invariance:
  cases: cases.inv.jsonl
  fields: [label]
  ops: [typos, casing, ticket_greeting]
gate:
  metrics:
    invariance:
      min: 0.9
```

### Label-free invariance tests

`kasauti perturb --suite NAME --ops LIST --out cases.inv.jsonl` writes variants of your
cases. A variant has id `<source id>~<operator>` and an empty `expected`: the reference is
whatever the feature returned for the source. The `invariance` block names that file and
the output `fields` that must not change. Each variant runs beside the suite, and the share
of variants whose fields match their source is the `invariance` metric. Gate it with `min`
like any other metric. `--seed` makes the variants repeatable; commit the file.

Start with operators that cannot change the right answer: `typos` and `casing` (they leave
identifiers and digits alone), `whitespace`, `field_order`, `distractor`, and your pack's
own operator. A variant is never a safety case, so a flaky variant cannot fail the gate
through the safety rule. With more than one trial at temperature above 0, read
`invariance` beside `consistency`: a feature that disagrees with itself also disagrees
with its variants.

### What the gate can claim at level 0

- **Can:** fail on any safety case, on a floor (`min`) such as every label being valid,
  and on unstable behaviour (`invariance` under its floor). End as `error`, not `fail`,
  when too many outputs are target errors (`max_error_rate`, default 5%).
- **Cannot:** say anything about accuracy. There are no labels. With fewer than 20 shared
  cases (`min_shared_cases`) the base-against-head comparison is skipped, and the comment
  says so. If the gate has a `max_drop` or `max_rise` rule, every pull request on such a
  small suite ends as WARN (exit code 0, the job stays green), never PASS: nothing was
  compared, so nothing shows the change is safe. A gate with floors only passes as before.

**Done when:** `kasauti validate` prints `valid`; the audit reports that the do-nothing
targets fail the suite; a pull request shows one sticky comment with a verdict; and a
deliberate break (a prompt that drops the security label) turns it to FAIL.

## Level 1: about 30 labelled cases

**The product must have:** about 30 cases with the correct answer in `expected`, written or
checked by a person who knows the domain, and the level 0 suite running on every pull
request.

**Steps:**

- [ ] Add `expected` values to 30 cases. Keep the 20 inputs from level 0 and add the cases
      people actually get wrong.
- [ ] Check that a check compares against `expected` with its own metric name. The
      `classification` template already has one: the `equals` check with
      `metric: accuracy` and `field: label`. With another pack, add one to `checks:`.
- [ ] Run the suite on `main` once and read the levels it reaches.
- [ ] Set each floor a little under that level. Run `kasauti power --suite tickets` to see
      the smallest drop the suite can detect. In the suite's `gate:` `metrics:`
      `accuracy:`, change the template's `min: 0.8` to a value from your run, and its
      `max_drop: 0.05` to a value no tighter than `kasauti power` says. Change the values;
      do not add a second `accuracy:` key.

**Can claim:** blocks a head that falls under a floor, and a large drop that the evidence
supports. The comment prints the detectable drop for each metric, so a reader sees how
large a drop could pass unseen.

**Cannot claim:** that a small drop did not happen. At 30 cases the detectable drop is
usually large (tens of points on a pass-or-fail metric). A drop smaller than that is
reported as `warn` or not at all. A pull request that removes cases until fewer than 20 units
are shared by base and head skips the comparison, and ends as WARN with
`comparison skipped: only N shared units (need 20)` first in the comment.

**Done when:** every gated metric has a floor taken from a real run, and the comment's
detectable-drop column has a number for each of them.

## Level 2: 100 or more cases

**The product must have:** 100 or more labelled cases, a share of them held out, and, for
anything a regex cannot judge, a written rubric and at least 50 human labels.

**Steps:**

- [ ] Mark about a fifth of the cases `"split": "holdout"`. Pull requests never load them;
      the reusable workflow runs them on pushes to `main` and writes the gap to the job
      summary.
- [ ] Give related cases (variants of one client, one document) the same `cluster`, so
      they count as one unit.
- [ ] Set `max_drop` on the key metrics. A drop fails when the estimate is beyond
      `max_drop` and `P(worse)` reaches `p_threshold` (default 0.97) after the Holm
      step-down over all gated metrics.
- [ ] For anything a regex cannot judge, add a `judge` check (below), label at least 50
      outputs by hand, at least 25 of each class, and calibrate the judge.
- [ ] For a model at temperature above 0, set `trials: 3` and gate reliability with
      `min_pass_k` and `min_consistency` (below).
- [ ] Merge the level 2 fragment (below) into the `tickets` suite.

### Level 2 fragment

This assumes your feature also returns a `reason` field, the text a judge reads. Merge it
into the `tickets` suite:

- add `trials: 3` as a new suite key;
- append the `judge` entry to the end of the suite's `checks:` list;
- under the suite's `gate:` `metrics:`, add `min_pass_k` and `min_consistency` inside
  the existing `accuracy:` (keep its `min` and `max_drop`), and add `reason_supported:`
  as a new metric;
- add `p_threshold`, `min_shared_cases` and `on_inconclusive` to the suite's `gate:`.
  They are written out here with their default values, to show where they go.

Write `rubric.yaml` (below) next to `kasauti.yaml` first: `kasauti validate` reads it.

<!-- kasauti-doc: fragment -->
```yaml
trials: 3
checks:
  - check: judge
    metric: reason_supported
    field: reason
    rubric: rubric.yaml
    model: gpt-4.1-mini   # placeholder: pick a judge from another model family than the target
gate:
  metrics:
    accuracy:
      min_pass_k: 0.8       # placeholder
      min_consistency: 0.9  # placeholder
    reason_supported:
      min: 0.8              # placeholder
  p_threshold: 0.97
  min_shared_cases: 20
  on_inconclusive: warn
```

### The `judge` check

The `judge` check sends the case input and one output field to an LLM with a yes/no
rubric, and passes when enough criteria are answered yes. Its params:

| Param | Required | Default | Meaning |
| --- | --- | --- | --- |
| `rubric` | yes | | Path to the rubric YAML, relative to `kasauti.yaml` |
| `model` | yes | | Judge model id |
| `base_url` | no | `https://api.openai.com/v1` | OpenAI-compatible base URL of the judge |
| `api_key_env` | no | `OPENAI_API_KEY` | Environment variable holding the judge's API key |
| `threshold` | no | `1.0` | Share of criteria that must be yes for a pass, above 0 and at most 1 |
| `calibration` | no | | Path to the calibration JSON from `kasauti judge calibrate` |

`field` names the output field to judge; without it the whole output is judged (a
non-string value as canonical JSON). `kasauti validate` reads the rubric and calibration
files and needs no API key; `kasauti run`, `kasauti ci` and `kasauti audit` stop with exit
code 2, before any target call, when the variable named by `api_key_env` is not set.
`api_key_env` may not be `GITHUB_TOKEN` or start with `ACTIONS_`, and `base_url` must be
https unless the host is loopback.
Pick a judge from another model family than the target: Kasauti warns when the families
match. The value that feeds a judge metric is the pass decision (1 or 0) per case.

**The rubric file** is YAML. `version` is an integer or a quoted string. Each criterion
has an `id` with no spaces, unique in the rubric, and a yes/no `question`:

<!-- kasauti-doc: rubric -->
```yaml
name: reason-supported
version: 1
criteria:
  - id: names_evidence
    question: Does the reason quote or name something the ticket actually says?
  - id: matches_label
    question: Does the reason support the label the classifier gave?
```

Changing the rubric, or upgrading to a Kasauti whose judge prompt changed, changes the
rubric hash and voids every calibration made with the old one.

**The labels file** holds one human yes/no verdict per judged output. As CSV it has the
header columns `id`, `output` and `human`, and optionally `input`. Every cell is text.
`human` is one of `yes`, `y`, `true`, `t`, `1` or `no`, `n`, `false`, `f`, `0`, in any
case:

<!-- kasauti-doc: labels -->
```csv
id,input,output,human
lab-001,My card was charged twice.,The ticket says the card was charged twice.,yes
lab-002,The dashboard will not load.,The customer asks about pricing.,no
```

As JSON Lines (a `.jsonl` or `.ndjson` file) it holds one object per line with the same
keys. `human` must be a JSON boolean, and `output` and `input` may be any JSON value. To
calibrate exactly what the check judges, put the target's real output field in `output`
and the case input in `input`:

<!-- kasauti-doc: labels -->
```jsonl
{"id": "lab-001", "input": {"text": "My card was charged twice."}, "output": "The ticket says the card was charged twice.", "human": true}
{"id": "lab-002", "input": {"text": "The dashboard will not load."}, "output": "The customer asks about pricing.", "human": false}
```

Label ids must be unique. The two lines above show the format; a calibration that can
block needs at least 50.

**Calibrate** with
`kasauti judge calibrate --rubric rubric.yaml --labels labels.csv --model gpt-4.1-mini --out calibration.json`.
Pass `--threshold`, `--base-url` and `--api-key-env` when the check sets `threshold`,
`base_url` or `api_key_env`; the key is read from `OPENAI_API_KEY` by default. The
command judges every label, writes the calibration (sensitivity, specificity, the counts
of each class, the rubric hash, the model and the threshold) and prints how firm it is.
Then add `calibration: calibration.json` to the `judge` entry.

**When the judge can block.** A judge-scored metric can fail the gate only when its
calibration has all of these:

- 50 labels in total, and at least 25 of each class (human yes and human no);
- sensitivity plus specificity minus one (Youden's J) of 0.5 or more;
- the same rubric (by hash), the same model and the same threshold as the check.

Otherwise the metric is still scored and reported, and a drop on it can make the verdict
`warn`, but never `fail`. `kasauti validate` says when a calibration file was made for
another rubric, model or threshold. With a calibration of the current rubric and model,
the metric is reported corrected for the judge's measured error, whether or not it can
block.

### Reliability gates

With `trials` above 1, each case runs several times and the comment shows two more
numbers per metric:

- `pass^k`: the share of cases that passed on every trial. Gate it with `min_pass_k`.
- consistency: the share of cases whose trials all agree, all pass or all fail. Gate it
  with `min_consistency`.

Both are floors between 0 and 1, set inside a metric's entry under `gate:` `metrics:`.
`kasauti validate` reports a problem when either is set while `trials` is 1, when either
is outside 0 to 1, and when either is set on `cost_usd` or `latency_ms`, which are
measured, not passed or failed.

### Confidence checks

If your feature reports a confidence per field, two checks gate it. `silent_error`
fails a case whose field is wrong while its confidence is at or above `threshold`
(default 0.8). `brier` scores `1 - (confidence - correct)^2` per case and passes at
`pass_threshold` (default 0.75). Both read the confidence from `confidence.<field>`
unless `confidence_field` names another path, and both produce metrics you can gate with
`min` and `max_drop`. The aggregate calibration error
(`kasauti.checks.confidence.calibration_error` and `debiased_calibration_error`) is a
helper function you call on a run's values, not a metric: it cannot be gated.

**Can claim:** blocks a moderate regression with a stated probability that head is worse.
Reports the holdout gap, so overfitting to the dev split shows.

**Cannot claim:** that `P(worse)` is the probability that the drop exceeds `max_drop`. It is
the evidence that head is worse at all. A judge-scored metric is only as good as its
calibration.

**Done when:** `kasauti power` reports a detectable drop at or under the `max_drop` you set,
the holdout job runs on `main`, and every judge that should block has a calibration file
that meets the rule above.

## Level 3: in production

**The product must have:** a way to see real failures (support tickets, user corrections,
logs) and an owner who turns them into cases.

**Steps:**

- [ ] Each real failure becomes a case, anonymised, with a synthetic value in place of
      anything private. A failure that must never repeat becomes a safety case.
- [ ] Run `kasauti audit --suite tickets --run run.json` on a recent run every month, and
      track the kill rate per check. A check that kills nothing is not testing anything.
- [ ] Refresh the invariance file when cases change: rerun `kasauti perturb` with the same
      `--seed`.
- [ ] Re-calibrate a judge whenever its rubric or model changes; the old calibration
      stops counting by itself, because it records the rubric hash and model.

**Can claim:** the suite still tests what the product does now, and the audit shows which
checks have gone soft.

**Cannot claim:** coverage of failures nobody has reported yet.

**Done when:** new cases arrive from production every month and the kill rate is recorded.

## The whole file

A complete `kasauti.yaml` at level 2, for reference:

<!-- kasauti-doc: full-config -->
```yaml
schema_version: 1
suites:
  - name: tickets
    pack: classification
    target:
      type: command
      run: "{python} target.py"
      timeout_s: 30
      env: [OPENAI_API_KEY]
    cases: cases.jsonl
    fingerprint:
      - target.py
      - prompts/classify.txt
    fingerprint_env: [TICKETS_MODEL]
    trials: 3
    checks:
      - check: label_in_set
        field: label
        labels: [billing, bug, account, security, other]
      - check: equals
        metric: accuracy
        field: label
      - check: equals
        metric: security_label
        field: label
        tags: [security]
    invariance:
      cases: cases.inv.jsonl
      fields: [label]
      ops: [typos, casing, ticket_greeting]
    gate:
      metrics:
        label_in_set:
          min: 1.0
        accuracy:
          min: 0.85            # placeholder
          max_drop: 0.05       # placeholder
          min_pass_k: 0.8      # placeholder
          min_consistency: 0.9 # placeholder
        invariance:
          min: 0.9             # placeholder
        latency_ms:
          max_rise: 500        # placeholder
      max_error_rate: 0.05
      on_inconclusive: warn
```

## The caller workflow

Add `.github/workflows/eval.yml`. This is the workflow from `docs/ci.md` with the suite
this page builds, `tickets`; read that page for the optional inputs, secrets and fork
rules. Pin the workflow by full commit SHA, with the release tag in a comment.

The `uses:` line needs a released commit of a public repository: GitHub can call a
reusable workflow only from a public repository (or one shared with yours), and
`<release commit sha>` is the commit of a Kasauti release tag. Until the first release
there is no such commit to pin.

<!-- kasauti-doc: workflow -->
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
    with: {suite: tickets}
    secrets: {OPENAI_API_KEY: "${{ secrets.OPENAI_API_KEY }}"}
```

The suite lives in `eval`, so add `config: eval/kasauti.yaml` to `with:`, next to
`suite`, when `eval.yml` runs from the repository root. One job runs one suite. For a
second suite, copy the `kasauti` job under a new name with the other suite. A target's
secrets go under `secrets`, and the target sees them only if they are listed under its
`env`. Fork pull requests get no secrets and run from the output cache only; a cache miss
ends as `error`.

To run the same thing on your machine: `kasauti ci --suite tickets --base-dir ../base --no-comment`,
with the base commit checked out in `../base`.

## Reading the PR comment

The comment has one headline, then safety failures, then a metric table, then the cases
that flipped.

- **Verdict.** `PASS`: no blocking change found. `WARN`: this does not block, but read
  the reasons: a drop with weak evidence, a comparison that could not run, a safety case
  removed or demoted, or cases that crashed only in head. `FAIL`: this change blocks the merge. `ERROR`: too many
  outputs were target or judge errors to judge the change. An outage is `error`, never a
  regression. Exit codes: 0 pass or warn, 1 fail, 2 error.
- **Safety failures** are listed first, as `<case id>: <check> (trial <n>)`. Any entry
  fails the gate.
- **P(worse)** is the evidence that head is worse than base at all, from a paired
  comparison over cases present in both runs. It is not the probability that the drop is
  larger than `max_drop`.
- **Detectable drop** is the smallest true drop this suite would catch in 80% of runs. A
  drop smaller than this can merge unseen. `none: suite too small` means no drop of any
  size would be caught. `n/a` means the comparison was skipped (for example fewer than
  `min_shared_cases` shared units).
- **Flipped cases** are case ids that passed on base and fail on head (`flipped to fail`),
  and the reverse, listed for pass-or-fail metrics. Read these first: they are what
  changed.
- Graded metrics are marked: their `P(worse)` comes from a seeded permutation test and the
  interval is approximate.

Case inputs and outputs are not printed unless `show-inputs` is on. Keep it off on a public
repository unless your cases are public.

### What `warn` means, and when to set `on_inconclusive: fail`

`warn` means a gated metric fell by more than its `max_drop`, but the evidence that head is
worse at all did not reach `p_threshold` after the Holm step-down. It exits 0 and does not
block. It also covers a judge-scored metric whose judge is not calibrated to block. Someone
must read a `warn`: it is the gate saying "this might be a regression and I cannot tell".

Set `on_inconclusive: fail` when a merged regression costs more than a blocked merge, for
example on a feature that touches money or tax filings, and accept that some pull requests
will be blocked on weak evidence and need a re-run or more cases. Leave it at `warn` while
the suite is small: at level 0 and level 1, a `fail` on weak evidence blocks good changes
often.

## Trust model

A same-repository pull request can edit `kasauti.yaml`, the cases, the target code and the
workflow, so its author is trusted with the job's secrets, as in any CI that runs
pull-request code; fork pull requests get no secrets and run from the cache only. Kasauti's
guards (the `env` allowlist, no stored stderr, aggregates-only comments) are defence in
depth, not a sandbox: see [`SECURITY.md`](../SECURITY.md).
