<!-- kasauti:report suite=toy -->
## Kasauti FAIL: this change blocks the merge

Suite **toy** · exit code 1 · error rate 0.0%

- answer: dropped 0.200 (max\_drop 0.020) with P(worse) 100.0%

### Metrics

| Metric | Kind | Base | Head | Change | Interval | P(worse) | Detectable drop | n |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| answer | binary | 1.000 | 0.800 | -0.200 | [-0.331, -0.094] | 100.0% | 0.075 | 40 |
| latency\_ms | graded | 12.0 | 12.0 | 0.000 | [0.000, 0.000] | 50.0% | n/a | 40 |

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
