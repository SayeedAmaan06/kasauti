"""Commands that call no target and no judge never import the HTTP or judge stack.

Each case runs in a fresh child interpreter, so modules imported by other tests in
this process cannot hide a regression. The example suite has no judge check.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "invoice-extraction"
RUNS = EXAMPLE / "runs"
FORBIDDEN = ("httpx", "jsonschema", "kasauti.clients.openai_compat", "asyncio")

CHILD = """
import json, sys
from kasauti.cli import app
argv = json.loads(sys.argv[1])
if argv:
    try:
        app(argv, prog_name="kasauti")
    except SystemExit as exc:
        code = exc.code
    else:
        code = 0
else:
    code = 0
loaded = [m for m in json.loads(sys.argv[2]) if m in sys.modules]
print(json.dumps({"code": code, "loaded": loaded}))
"""


def _loaded_after(argv: list[str], cwd: Path) -> tuple[object, list[str]]:
    done = subprocess.run(
        [sys.executable, "-c", CHILD, json.dumps(argv), json.dumps(FORBIDDEN)],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=120,
    )
    last = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
    assert last.startswith("{"), done.stderr[-2000:]
    result = json.loads(last)
    return result["code"], result["loaded"]


def test_importing_the_cli_loads_no_http_or_judge_module() -> None:
    code, loaded = _loaded_after([], ROOT)
    assert code == 0
    assert loaded == []


@pytest.mark.parametrize(
    ("argv", "expected_code"),
    [
        (["--help"], 0),
        (["gate", "--comparison", str(RUNS / "dates" / "cmp.json")], 1),
        (["report", "--comparison", str(RUNS / "dates" / "cmp.json"), "--format", "md"], 0),
        (["report", "--comparison", str(RUNS / "dates" / "cmp.json"), "--format", "json"], 0),
        (["validate"], 0),
    ],
    ids=["help", "gate", "report-md", "report-json", "validate"],
)
def test_commands_without_a_target_or_judge_stay_light(argv: list[str], expected_code: int) -> None:
    code, loaded = _loaded_after(argv, EXAMPLE)
    assert code == expected_code
    assert loaded == []


def test_compare_on_a_suite_with_no_judge_stays_light(tmp_path: Path) -> None:
    argv = [
        "compare",
        "--base",
        str(RUNS / "baseline-dev.json"),
        "--head",
        str(RUNS / "dates" / "head.json"),
        "--out",
        str(tmp_path / "cmp.json"),
    ]
    code, loaded = _loaded_after(argv, EXAMPLE)
    assert code == 0
    assert (tmp_path / "cmp.json").is_file()
    assert loaded == []


def test_the_guard_sees_a_module_that_is_loaded() -> None:
    # The run command builds a target, so it does import the HTTP stack: proves the
    # child really reports what it loaded rather than always an empty list.
    code, loaded = _loaded_after(["run", "--help"], EXAMPLE)
    assert code == 0
    assert loaded == []
    probe = (
        "import json, sys, kasauti.pipeline; "
        "print(json.dumps({'code': 0, 'loaded': [m for m in json.loads(sys.argv[2]) "
        "if m in sys.modules]}))"
    )
    done = subprocess.run(
        [sys.executable, "-c", probe, "[]", json.dumps(FORBIDDEN)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=120,
    )
    assert "httpx" in json.loads(done.stdout.strip().splitlines()[-1])["loaded"]
