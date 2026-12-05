# 0018. A blocking judge needs 25 labels of each class, and a corrected metric fails only when its interval excludes zero

- Status: accepted
- Date: 2026-12-01
- Source: `AGENTS.md`, "Wave 2 additions" and "Decisions after the Wave 2 review"; `src/kasauti/judge/blocking.py`; `src/kasauti/gate.py`; commits `be8c204` and `611e4f2`

## Context

The plan (and record 0010) lets a judge block with "at least 50 human labels, and sensitivity plus specificity minus one of 0.5 or more". Fifty labels may hold only a handful of one class, and sensitivity measured on a few positive labels is not a measurement: with 20 labels in a class the corrected interval covered about 0.92 at extreme rates where 0.95 is nominal. Separately, a judge-corrected metric's interval is widened for calibration noise, but its `p_worse` is not.

## Decision

`judge_can_block` needs a calibration of the same rubric hash, model and threshold, with at least 50 labels in total, at least 25 of each class, and Youden's J (`q0 + q1 - 1`) of 0.5 or more. A judge-corrected metric that passes the Holm step-down fails only when its corrected interval lies wholly on the worse side of zero; otherwise it is inconclusive and `on_inconclusive` decides.

## Alternative

The plan's 50 labels with no per-class floor, and a corrected metric failing on `p_worse` alone.

## Consequences

Teams must label at least 25 yes and 25 no cases before a judge can block. A corrected metric needs stronger evidence than an uncorrected one, because the calibration noise counts. The README's feature table still says "fewer than 20 labels of each class"; the code and `AGENTS.md` say 25.
