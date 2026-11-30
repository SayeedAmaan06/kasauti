"""Rebuild the committed outputs: ``recorded/`` (the cache) and ``runs/`` (the run files).

    python record.py

Run it after changing ``extractor.py``, ``cases.jsonl`` or ``kasauti.yaml``; the tests
fail until you do. It calls the extractor for real, so it needs no API key either:

- the unchanged extractor on the dev and holdout splits, and each planted fault on the
  dev split, all into ``recorded/``;
- ``runs/baseline-dev.json`` and ``runs/baseline-holdout.json``, and for each fault
  ``runs/<fault>/head.json`` and ``runs/<fault>/cmp.json``, replayed from that cache.

``docs/results.md`` is built from ``runs/`` by ``scripts/build_results.py``.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from demo import EXAMPLE, REGRESSIONS, SUITE, kasauti, make_copy

RECORDED = EXAMPLE / "recorded"
RUNS = EXAMPLE / "runs"


def _check(code: int, what: str, allowed: tuple[int, ...] = (0,)) -> None:
    if code not in allowed:
        raise SystemExit(f"{what} exited {code}")


def record_cache(workdir: Path) -> None:
    """Fill a fresh recorded/ by calling the extractor for every split and fault."""
    shutil.rmtree(RECORDED, ignore_errors=True)
    RECORDED.mkdir()
    base = make_copy(workdir / "record-base")
    cache = ["--cache-dir", str(RECORDED)]
    for split in ("dev", "holdout"):
        out = f"record-{split}.json"
        code = kasauti(["run", "--suite", SUITE, "--split", split, "--out", out, *cache], base)
        _check(code, f"recording the {split} split")
    for regress in REGRESSIONS:
        head = make_copy(workdir / f"record-{'-'.join(regress)}", regress)
        code = kasauti(["run", "--suite", SUITE, "--out", "run.json", *cache], head)
        _check(code, f"recording {regress}")


def record_runs(workdir: Path) -> None:
    """Replay the cache into the run and comparison files kept in runs/."""
    shutil.rmtree(RUNS, ignore_errors=True)
    RUNS.mkdir()
    base = make_copy(workdir / "base")
    replay = ["--replay", "--cache-dir", str(RECORDED)]
    for split in ("dev", "holdout"):
        out = str(RUNS / f"baseline-{split}.json")
        code = kasauti(["run", "--suite", SUITE, "--split", split, "--out", out, *replay], base)
        _check(code, f"replaying the {split} split")
    for regress in REGRESSIONS:
        name = "-".join(regress)
        head = make_copy(workdir / f"head-{name}", regress)
        out_dir = workdir / f"out-{name}"
        args = ["ci", "--suite", SUITE, "--base-dir", "../base", *replay, "--out-dir", str(out_dir)]
        _check(kasauti(args, head), f"ci for {name}", allowed=(1,))
        (RUNS / name).mkdir()
        for file in ("head.json", "cmp.json"):
            shutil.copyfile(out_dir / file, RUNS / name / file)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="kasauti-record-") as tmp:
        record_cache(Path(tmp))
        record_runs(Path(tmp))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
