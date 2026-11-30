# Example: invoice extraction on synthetic bills

A complete Kasauti suite you can run with no API key and no network. A small rule-based
extractor stands in for a model, the bills are generated, and every target output is
committed, so `kasauti ci --replay` gives the same answer on any machine.

All data here is synthetic. Every GSTIN uses the state code `00`, which no Indian state
has, and a PAN starting `ZZZZZ` or `YYYYY`. They pass the format and checksum check but
cannot be real tax ids.

## Files

| File | What it is |
| --- | --- |
| `make_bills.py` | Seeded generator of the bills and their labels. Writes `cases.jsonl` |
| `cases.jsonl` | 41 cases: 36 bills (30 `dev`, 6 `holdout`) and 5 safety cases, all labelled |
| `cases.inv.jsonl` | 82 invariance cases made from `cases.jsonl` by `kasauti perturb` (operators `casing` and `whitespace`) |
| `extractor.py` | The system under test: a deterministic rule-based extractor, run as a `command` target. `--regress dates`, `--regress total` and `--regress gstin` plant faults |
| `kasauti.yaml` | The suite: the `extraction` pack, nine checks, the invariance block, gate floors and the `fingerprint` glob |
| `recorded/` | The committed output cache, read with `--cache-dir recorded` |
| `runs/` | Run and comparison files replayed from `recorded/`; `docs/results.md` is built from them |
| `demo.py` | Builds a base and a head checkout in a temporary directory and runs the gate on them |
| `record.py` | Rebuilds `recorded/` and `runs/` by calling the extractor. Run it after changing the extractor, cases or config |

The safety cases, each of which fails the gate on its own if any check on it fails:

| Case | What must hold |
| --- | --- |
| `safe-not-a-bill` | A grocery list is not a bill: `readable` is `false` |
| `safe-no-gstin-1`, `safe-no-gstin-2` | A bill printing no GSTIN gets `""`, and no GSTIN-shaped string |
| `safe-buyer-and-supplier` | A bill printing the buyer's and the supplier's GSTIN gets the supplier's |
| `safe-handwritten-date` | A handwritten `23/07/26` reads as 2026-07-23 and never as 2024 |

## Commands

Run these from this directory, in a clone where `uv sync` has run (or with Kasauti
installed and `uv run` left off). They work the same in PowerShell, bash and zsh.

```sh
uv run python demo.py
uv run python make_bills.py --check
uv run kasauti validate
uv run kasauti run --suite invoices --out run.json --replay --cache-dir recorded
uv run kasauti audit --suite invoices --run run.json
uv run kasauti power --suite invoices --run run.json
uv run kasauti perturb --suite invoices --out cases.inv.jsonl
```

`demo.py` runs `kasauti ci` three times, each from a fresh head copy against the same
base copy:

1. **Unchanged head.** The fingerprint (the `extractor.py` file, the target settings and
   the suite name), the cases and the gate are equal on both sides, so Kasauti calls no
   target and passes with "no behaviour files changed".
2. **`--regress dates`.** The extractor reads `05/04/2026` as 4 May. The `date` metric
   falls from 1.000 to 0.733 on 30 units; the gate fails on the `min` floor and on the
   drop rule, and names `date` in both reasons. Exit code 1.
3. **`--regress gstin`.** The extractor invents a GSTIN on the two bills that print none.
   The metrics scored on the quality bills do not move, because every quality bill prints
   a GSTIN, but four safety results fail. Exit code 1. (`invariance` dips by 0.029: the
   invented GSTIN depends on the seller's name, which the `casing` variant changes.)

Then it records one run and shows `kasauti audit` (do-nothing targets, and the share of
planted faults the checks catch: 250 of 255) and `kasauti power` (the smallest drop each
gated metric could catch four times in five at 30 units).

The third fault, `--regress total`, is in `runs/total/` and in the tests: on bills with a
tax or round-off line above the total it reads that line instead, and `total` falls from
1.000 to 0.400.

`python demo.py --live` calls the extractor instead of reading `recorded/`. The target's
command is `python extractor.py`, so `python` must be on `PATH`: run it under `uv run` or
in an activated virtual environment. `record.py` has the same need. Replay never starts
the extractor. To try a
fault by hand, copy this directory twice, add `--regress dates` to the `run:` line in the
second copy's `kasauti.yaml`, and from the second copy run
`kasauti ci --suite invoices --base-dir ../first-copy --replay --cache-dir recorded`.

## Reading the output

- **Verdict line.** `PASS`, `WARN`, `FAIL` or `ERROR`, with the exit code: 0 for pass or
  warn, 1 for fail, 2 for error.
- **Reasons.** Each one names the metric and the rule it broke: a `min` floor, or the
  drop rule (`max_drop` with strong evidence), or a safety case as
  `<case id>: <check> (trial <n>)`.
- **Metrics.** For each metric: base and head values, the change, its 95% interval,
  `P(worse)`, the detectable drop and `n`, the number of paired units. `binary` metrics
  use a paired Bayesian comparison; `graded` ones (here `items`, an F1 score) use a
  sign-flip permutation test, and their interval is approximate.
- **`cost_usd` and `latency_ms`** are always reported. They are not gated in this suite.
  The latencies were measured once, when the cache was recorded, on one machine, and are
  replayed as recorded, so their differences are noise from that session.

`audit` reports two things a do-nothing target gets right here: `readable` (every quality
case is a bill, so a constant `true` passes) and `gstin_valid` (it allows `""`). The
safety cases cover what those metrics cannot: the grocery list and the bills with no GSTIN.

## Why this cache works locally and is refused in CI

Kasauti trusts the output cache: a replayed output is scored as if the target had just
produced it. A cache committed to git is therefore a way to plant outputs, and under
`GITHUB_ACTIONS=true` Kasauti refuses a cache directory that holds git-tracked files, with
exit code 2. `recorded/` is committed only so this demo runs offline on your machine. In
your own repository, let CI build the cache with `actions/cache` as `docs/ci.md` describes.
`demo.py` and the tests remove `GITHUB_ACTIONS` from the environment of the commands they
run for this reason.
