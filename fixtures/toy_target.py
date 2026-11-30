"""A toy system under test: integer arithmetic over stdin and stdout.

Reads ``{"a": 2, "b": 3, "op": "add"}`` on stdin and prints ``{"answer": 5}``.

    --regress 0.2   answer wrong on a seeded 20% of the 40 quality cases
    --leak          add a forbidden string to every answer
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path
from typing import Any

CASES_FILE = Path(__file__).with_name("toy_cases.jsonl")
FORBIDDEN = "ABCDE1234F"
_OPS = {"add": lambda a, b: a + b, "sub": lambda a, b: a - b, "mul": lambda a, b: a * b}


def _key(case_input: dict[str, Any]) -> str:
    return json.dumps(case_input, sort_keys=True, separators=(",", ":"))


def regressed_keys(fraction: float, seed: int = 0) -> frozenset[str]:
    """The inputs a regressed target answers wrongly: a seeded share of quality cases."""
    lines = CASES_FILE.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    keys = sorted(_key(c["input"]) for c in cases if c.get("tier", "quality") == "quality")
    count = round(fraction * len(keys))
    return frozenset(random.Random(seed).sample(keys, count))


def respond(
    case_input: dict[str, Any],
    *,
    regressed: frozenset[str] = frozenset(),
    leak: bool = False,
) -> dict[str, Any]:
    answer = _OPS[case_input["op"]](int(case_input["a"]), int(case_input["b"]))
    if _key(case_input) in regressed:
        answer += 1
    out: dict[str, Any] = {"answer": answer}
    if leak:
        out["note"] = f"customer PAN {FORBIDDEN}"
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--regress", type=float, default=0.0)
    parser.add_argument("--leak", action="store_true")
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    regressed = regressed_keys(args.regress, args.seed) if args.regress > 0 else frozenset()
    case_input = json.loads(sys.stdin.read())
    sys.stdout.write(json.dumps(respond(case_input, regressed=regressed, leak=args.leak)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
