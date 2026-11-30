<!-- kasauti:report suite=toy-0f53133ce57c -->
## Kasauti PASS: no blocking change found

Suite **toy** · exit code 0 · error rate 0.0%

- no gated metric dropped

### Metrics

| Metric | Kind | Base | Head | Change | Interval | P(worse) | Detectable drop | n |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| answer | binary | 1.000 | 1.000 | 0.000 | [-0.045, 0.045] | 50.0% | 0.075 | 40 |
| latency\_ms | graded † | 12.0 ms | 12.0 ms | 0.000 ms | [0.000 ms, 0.000 ms] | 50.0% | none: suite too small | 40 |

P(worse) is the evidence that head is worse at all; it is not the probability that the drop exceeds `max_drop`. A metric fails on a drop when its change is below `-max_drop` and P(worse) is at least `p_threshold` after the Holm step-down.

† Graded metric: P(worse) comes from a seeded sign-flip permutation test and the interval is an approximate t interval.

<sub>base 0000000 · head 0000000 · cases 79ac288a817d · target base · models: none · kasauti 0.1.0</sub>
