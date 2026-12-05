# 0023. Reliability floors `min_pass_k` and `min_consistency`; aggregate calibration error is a helper, not a metric

- Status: accepted
- Date: 2026-12-01
- Source: `src/kasauti/models.py` (`MetricGate`); `src/kasauti/gate.py`; `src/kasauti/config.py`; `src/kasauti/checks/confidence.py`; `docs/public-api.md`; commits `cc62f97` and `da32ab4`

## Context

The plan's features table reports "`pass^k` and outcome consistency beside the mean" but gives no way to gate them; its `MetricGate` has only `min` and `max_drop`. The same table lists "calibration error" as a confidence check. Binned expected calibration error is biased upward at small n: a perfectly calibrated model scores about 0.14 at n=50 with 10 bins, so a gate on it would block calibrated models.

## Decision

`MetricGate` gains `min_pass_k` and `min_consistency`: floors on head, outside the Holm step-down. `kasauti validate` refuses them with one trial, outside [0, 1], or on `cost_usd` and `latency_ms`; if a floor cannot be computed at run time it warns. The confidence checks are `silent_error` (wrong but confident) and `brier`, a proper scoring rule. `calibration_error` and `debiased_calibration_error` in `kasauti.checks.confidence` are helper functions over a run's confidences, not metrics.

## Alternative

Report `pass^k` and consistency without floors, and ship calibration error as a gated metric, as the plan lists it.

## Consequences

Repeated-trial reliability can block a merge. Per-case confidence is gated through `brier` and `silent_error`; anyone who wants a calibration-error number computes it with the helpers and does not gate on it.
