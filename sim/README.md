# Gate simulation study

Measures how often Kasauti's CI gate blocks a pull request that changed nothing (false
block) and how often it lets a real drop through (miss), and compares it with three
simpler rules. The findings and the recommended `p_threshold` are in
[`results.md`](results.md); every number behind them is in [`results.json`](results.json).

## Run it

```
uv run python -m sim.study            # full grid, writes results.json and results.md
uv run python -m sim.study --quick    # small grid in under a minute, writes results_quick.*
uv run python -m sim.study --workers 4 --out some/dir
```

The full run took about 33 minutes on 12 worker processes on a busy machine; most of it is the check of
the fast path against the real gate. It exits 1 if that check finds any disagreement.
The JSON is byte-identical across reruns on the same Python minor version, whatever the
worker count: each cell draws from its own seed, derived from one master seed and the
cell's key. `results.md` differs between reruns only in its wall-time line.
`tests/sim/test_study.py` reruns the quick grid and compares it with the committed
`results_quick.json`; `tests/sim/test_published.py` checks that the claim in
`results.md` matches `results.json`.

## Modules

| File | What it does |
| --- | --- |
| `grid.py` | The full and quick grids, the master seed and the 5% target |
| `sampling.py` | Exact, platform-independent draws of paired tables, including correlated metric families |
| `exact.py` | Exact single-metric false-block rates over a fine grid of sizes and discordances, no simulation |
| `findings.py` | The prose findings in `results.md`, every number read from the JSON |
| `rules.py` | Rules 1 to 3: fixed threshold, CLT paired test, exact paired bootstrap |
| `shipped.py` | Rule 4, the shipped rule, as a fast path that calls the shipped `binary_p_worse` and `holm_reject` and reads the raw paired `delta` as `compare` does |
| `verify.py` | Builds real `RunResult` objects and checks the fast path against `compare` plus `decide` |
| `engine.py` | Draws the cells and counts blocks per rule, tolerance and threshold |
| `analysis.py` | False-block rates, the threshold search, its cost in miss rate |
| `tables.py`, `report.py` | Render `results.md` from the JSON |
| `study.py` | The command line |
