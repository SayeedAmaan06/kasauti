"""Rebuild the committed outputs: ``recorded/`` (the cache) and ``runs/`` (the run files).

    python record.py

Run it after changing ``extractor.py``, ``cases.jsonl`` or ``kasauti.yaml``; the tests
fail until you do. It calls the extractor for real, so it needs no API key either:

- the unchanged extractor on the dev and holdout splits, and each planted fault on the
  dev split, all into ``recorded/``;
- ``runs/baseline-dev.json`` and ``runs/baseline-holdout.json``, and for each fault
  ``runs/<fault>/head.json`` and ``runs/<fault>/cmp.json``, replayed from that cache.

Both are built in a temporary directory and moved into place only when every command
succeeded, so a failed recording leaves the committed files as they were.
``docs/results.md`` is built from ``runs/`` by ``scripts/build_results.py``.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from demo import EXAMPLE, REGRESSIONS, SUITE, make_copy, subprocess_runner

RECORDED = EXAMPLE / "recorded"
RUNS = EXAMPLE / "runs"


def kasauti(args: list[str], cwd: Path, what: str, allowed: tuple[int, ...] = (0,)) -> None:
    """Run one command, print it, and stop the recording if its exit code is not allowed."""
    sys.stdout.write(f"$ kasauti {' '.join(args)}\n")
    code, output = subprocess_runner(args, cwd)
    sys.stdout.write(f"{output}\n(exit code {code})\n\n")
    if code not in allowed:
        raise SystemExit(f"{what} exited {code}")


def record_cache(workdir: Path, cache_dir: Path) -> None:
    """Fill ``cache_dir`` by calling the extractor for every split and fault."""
    base = make_copy(workdir / "record-base")
    cache = ["--cache-dir", str(cache_dir)]
    for split in ("dev", "holdout"):
        args = ["run", "--suite", SUITE, "--split", split, "--out", f"record-{split}.json"]
        kasauti([*args, *cache], base, f"recording the {split} split")
    for regress in REGRESSIONS:
        head = make_copy(workdir / f"record-{'-'.join(regress)}", regress)
        kasauti(
            ["run", "--suite", SUITE, "--out", "run.json", *cache], head, f"recording {regress}"
        )


def record_runs(workdir: Path, cache_dir: Path, runs_dir: Path) -> None:
    """Replay ``cache_dir`` into the run and comparison files for runs/."""
    base = make_copy(workdir / "base")
    replay = ["--replay", "--cache-dir", str(cache_dir)]
    for split in ("dev", "holdout"):
        out = str(runs_dir / f"baseline-{split}.json")
        args = ["run", "--suite", SUITE, "--split", split, "--out", out]
        kasauti([*args, *replay], base, f"replaying the {split} split")
    for regress in REGRESSIONS:
        name = "-".join(regress)
        head = make_copy(workdir / f"head-{name}", regress)
        out_dir = workdir / f"out-{name}"
        args = ["ci", "--suite", SUITE, "--base-dir", "../base", *replay, "--out-dir", str(out_dir)]
        kasauti(args, head, f"ci for {name}", allowed=(1,))
        (runs_dir / name).mkdir()
        for file in ("head.json", "cmp.json"):
            shutil.copyfile(out_dir / file, runs_dir / name / file)


def _replace(target: Path, built: Path) -> None:
    shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(built), str(target))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="kasauti-record-") as tmp:
        work = Path(tmp)
        cache_dir, runs_dir = work / "recorded", work / "runs"
        cache_dir.mkdir()
        runs_dir.mkdir()
        record_cache(work, cache_dir)
        record_runs(work, cache_dir, runs_dir)
        _replace(RECORDED, cache_dir)
        _replace(RUNS, runs_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
