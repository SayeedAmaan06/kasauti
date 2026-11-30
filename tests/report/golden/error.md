<!-- kasauti:report suite=toy -->
## Kasauti ERROR: too many errors to judge this change

Suite **toy** · exit code 2 · error rate 11.9%

- error rate 11.9% is above max\_error\_rate 5.0%

### Metrics

| Metric | Kind | Base | Head | Change | Interval | P(worse) | Detectable drop | n |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| answer | binary | 1.000 | 0.914 | -0.086 | [-0.190, -0.010] | 98.5% | 0.083 | 35 |
| latency\_ms | graded | 12.0 | 12.0 | 0.000 | [0.000, 0.000] | 50.0% | n/a | 40 |

### answer: flipped to fail (3)

- t002
- t010
- t018

### Notes (1)

- 5 head outputs errored and were left out of the metrics

<sub>base 0000000 · head 2222222 · cases 79ac288a817d · target base / head · models: none · kasauti 0.1.0</sub>
