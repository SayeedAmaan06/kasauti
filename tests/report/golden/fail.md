<!-- kasauti:report suite=toy-0f53133ce57c -->
## Kasauti FAIL: this change blocks the merge

Suite **toy** · exit code 1 · error rate 0.0%

- answer: dropped 0.200 (max\_drop 0.020) with P(worse) 100.0%

### Metrics

| Metric | Kind | Base | Head | Change | Interval | P(worse) | Detectable change | n |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| answer | binary | 1.000 | 0.800 | -0.200 | [-0.331, -0.094] | 100.0% | 0.075 | 40 |
| latency\_ms | graded † | 12.0 ms | 12.0 ms | 0.000 ms | [0.000 ms, 0.000 ms] | n/a | none: suite too small | 40 |

n counts the units (cases, or clusters of cases) present in both runs. Base and Head are each run's own levels over all its cases; Change is head minus base over the shared units only. P(worse) is n/a when nothing changed.

P(worse) is the evidence that head is worse at all; it is not the probability that the drop exceeds `max_drop`. A metric fails on a drop when its change is below `-max_drop` and P(worse) is at least `p_threshold` after the Holm step-down.

Detectable change is the smallest drop the suite would catch; for `cost_usd` and `latency_ms` it is the smallest rise.

† Graded metric: P(worse) comes from a seeded sign-flip permutation test and the interval is an approximate t interval.

### answer: flipped to fail (8)

- t011
- t024
- t027
- t031
- t032
- t033
- t038
- t039

<sub>base 0000000 · head 1111111 · cases 79ac288a817d · target base / head · models: none · kasauti 0.1.0</sub>
