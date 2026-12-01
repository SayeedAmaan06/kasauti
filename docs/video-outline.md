# Five-minute walkthrough: outline

Audience: an engineer who owns an AI feature and has heard of evals but not of Kasauti.
Everything shown runs from a clone with no API key. Record at a terminal width of 120
columns so the metric lines do not wrap.

## 0:00 to 0:30 The problem

- One sentence: a prompt or model change can quietly make an AI feature worse, and a
  test suite of 30 to 300 cases is too small for "the average went down" to mean much.
- Show the question the gate answers on a pull request: is head worse than base, and how
  sure are we?

## 0:30 to 1:15 The example suite

- Open `examples/invoice-extraction/`. Show one bill in `cases.jsonl` and its labels.
- Show `extractor.py` briefly: a rule-based stand-in for a model, run as a `command`
  target. Point at the `--regress` flags.
- Show `kasauti.yaml`: the checks, the safety cases (a non-bill, bills with no GSTIN, a
  buyer and a supplier GSTIN, a handwritten date), the invariance block, the gate floors,
  and the `fingerprint` glob.

## 1:15 to 2:45 The demo

- Run `uv run python demo.py` in `examples/invoice-extraction`.
- Case 1, unchanged head: pass, no target called, because nothing that decides behaviour
  changed.
- Case 2, `--regress dates`: fail. Read the two reasons aloud: the `min` floor, then the
  drop rule. Point at `P(worse)` and say what it is not: not the probability that the drop
  is larger than `max_drop`.
- Case 3, `--regress total`: fail on `total`, the same two rules.
- Case 4, `--regress gstin`: fail on four safety results while the metrics scored on the
  quality bills stay flat. Safety results are never averaged.

## 2:45 to 3:30 Can the suite see the problem at all?

- The audit output: do-nothing targets, and the kill rate of planted faults (250 of 255).
  Point at the two metrics a constant target passes (`readable`, `gstin_valid`) and the
  safety cases that cover them.
- The power output and the detectable drop column: with 30 cases, drops below about 0.27
  can pass. The fix is more cases, not a looser threshold.

## 3:30 to 4:15 Adding it to a repository

- `kasauti init --pack extraction`, then `kasauti validate`.
- The ten-line workflow from the README, pinned by commit SHA.
- One sentence each: pull requests run the dev split only; fork pull requests run from the
  cache with no secrets; the committed demo cache would be refused in CI.

## 4:15 to 5:00 What it is and is not

- Integration and proof, not a new method: show the features table with a paper beside
  each row.
- The limits, read from the README: binary metrics are the proven path, graded metrics are
  approximate, nothing has run on real product data yet, the Action has not run on GitHub.
- Close on `docs/results.md`: every number in it is built from run files by a script.
