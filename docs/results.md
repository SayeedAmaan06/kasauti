# Results

Built by `scripts/build_results.py` from the run and comparison files named below. Do not edit by hand: change the runs and rebuild. Values are means over units (a case, or a cluster of related cases); intervals are 95% Wilson intervals for binary metrics. Hashes are the first 12 characters of the manifest's cases hash and target fingerprint.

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
