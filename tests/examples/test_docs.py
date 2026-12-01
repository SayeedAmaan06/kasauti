"""The two READMEs cannot rot: commands are run or checked, quoted output is compared.

- Every ``kasauti`` command line in either README, in a code block or inline code, names
  a real subcommand and only options its ``--help`` lists.
- Every line of a ``sh`` block is executed in a fresh copy of the example and must exit 0.
- The demo output quoted in the root README appears, line for line and in order, in a
  fresh run of ``demo.py`` after normalising paths, hashes and timings. ``[...]`` marks a
  trimmed stretch.
"""

from __future__ import annotations

import re
import shlex
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from example_helpers import EXAMPLE, ROOT, DemoRun, cli, normalise, run
from typer.testing import CliRunner

from kasauti.cli import app

README = ROOT / "README.md"
EXAMPLE_README = EXAMPLE / "README.md"
FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.MULTILINE | re.DOTALL)
INLINE = re.compile(r"`((?:uv run )?kasauti [^`]+)`")
OPTION = re.compile(r"--[a-z][a-z-]*")
GROUPS = {"judge"}
TRIM = "[...]"
# Lines a reader runs once to set up a clone; the tests run in a copy instead.
SETUP_PREFIXES = ("git clone ", "cd kasauti", "uv sync")


def blocks(path: Path) -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in FENCE.finditer(path.read_text(encoding="utf-8"))]


def command_lines(path: Path) -> list[str]:
    """Every kasauti command in the file: in any code block, or in inline code."""
    text = path.read_text(encoding="utf-8")
    found = [m.group(1) for m in INLINE.finditer(text)]
    for _, body in blocks(path):
        for line in body.splitlines():
            stripped = line.strip().removeprefix("$ ").removeprefix("uv run ")
            if stripped.startswith("kasauti "):
                found.append(stripped)
    return [line.removeprefix("uv run ") for line in found]


def _help(words: list[str]) -> str:
    result = CliRunner().invoke(app, [*words, "--help"], terminal_width=200)
    assert result.exit_code == 0, f"kasauti {' '.join(words)} --help failed"
    return result.output


def _subcommand(tokens: list[str]) -> list[str]:
    words = [tokens[1]]
    if tokens[1] in GROUPS and len(tokens) > 2:
        words.append(tokens[2])
    return words


def check_against_help(line: str) -> None:
    tokens = line.split()
    words = _subcommand(tokens)
    text = _help(words)
    for option in OPTION.findall(line):
        whole = re.compile(rf"(?<![\w-]){re.escape(option)}(?![\w-])")
        assert whole.search(text), f"{line!r}: {option} is not an option of kasauti {words}"


@pytest.mark.parametrize("path", [README, EXAMPLE_README], ids=["README", "example README"])
def test_every_kasauti_command_matches_its_help(path: Path) -> None:
    lines = command_lines(path)
    assert lines, f"no kasauti commands found in {path.name}"
    for line in lines:
        check_against_help(line)


@dataclass
class Sandbox:
    """A stand-in for a clone: only examples/invoice-extraction, copied.

    ``kasauti`` lines run in this process (the same code as the console script, without
    a Kasauti import per line); ``python`` lines run as child processes. Lines in
    ``skip`` are run by another test.
    """

    root: Path
    cwd: Path
    monkeypatch: pytest.MonkeyPatch
    skip: frozenset[str] = frozenset()
    outputs: list[str] = field(default_factory=list)

    def execute(self, line: str) -> None:
        if line.startswith(SETUP_PREFIXES) or line in self.skip:
            return
        if line.startswith("cd "):
            self.cwd = self.cwd / line.removeprefix("cd ").strip()
            assert self.cwd.is_dir(), line
            return
        tokens = shlex.split(line.removeprefix("uv run "))
        if tokens[0] == "kasauti":
            result = cli(tokens[1:], self.cwd, self.monkeypatch)
            assert result.exit_code == 0, f"{line!r} exited {result.exit_code}: {result.output}"
            self.outputs.append(result.output)
            return
        if tokens[0] != "python":
            raise AssertionError(f"the docs test does not know how to run {line!r}")
        done = run([sys.executable, *tokens[1:]], self.cwd)
        assert done.returncode == 0, f"{line!r} exited {done.returncode}: {done.stderr[-500:]}"
        self.outputs.append(done.stdout)


def make_sandbox(
    tmp_path: Path, start: str, monkeypatch: pytest.MonkeyPatch, skip: frozenset[str] = frozenset()
) -> Sandbox:
    dest = tmp_path / "examples" / "invoice-extraction"
    shutil.copytree(EXAMPLE, dest, ignore=shutil.ignore_patterns(".kasauti", "__pycache__"))
    return Sandbox(root=tmp_path, cwd=tmp_path / start, monkeypatch=monkeypatch, skip=skip)


def sh_lines(path: Path) -> list[str]:
    return [
        line.strip()
        for lang, body in blocks(path)
        if lang == "sh"
        for line in body.splitlines()
        if line.strip()
    ]


def run_sh_blocks(path: Path, sandbox: Sandbox) -> None:
    for line in sh_lines(path):
        sandbox.execute(line)


DEMO_LINE = "uv run python demo.py"
KILLED = re.compile(r"`(Killed \d+ of \d+ mutants \(\d+%\))`")


def test_example_readme_commands_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The demo line is run once, by the shared demo_run fixture.
    assert DEMO_LINE in sh_lines(EXAMPLE_README)
    sandbox = make_sandbox(
        tmp_path, "examples/invoice-extraction", monkeypatch, skip=frozenset({DEMO_LINE})
    )
    run_sh_blocks(EXAMPLE_README, sandbox)
    quoted = KILLED.search(EXAMPLE_README.read_text(encoding="utf-8"))
    assert quoted is not None, "the example README no longer quotes the audit kill line"
    assert any(quoted.group(1) in out for out in sandbox.outputs)


def test_root_readme_commands_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert DEMO_LINE in sh_lines(README)
    sandbox = make_sandbox(tmp_path, ".", monkeypatch, skip=frozenset({DEMO_LINE}))
    run_sh_blocks(README, sandbox)
    assert sandbox.cwd == tmp_path / "examples" / "invoice-extraction"
    assert sandbox.outputs, "no command in the root README ran"


def quoted_demo_output() -> list[str]:
    for lang, body in blocks(README):
        if lang == "text" and "## 1. A pull request" in body:
            return body.splitlines()
    raise AssertionError("README.md has no quoted demo output")


def assert_in_order(quoted: list[str], actual: list[str]) -> None:
    """Each quoted line appears in ``actual`` after the previous one; ``[...]`` skips."""
    position = 0
    contiguous = True
    for line in quoted:
        if line.strip() == TRIM:
            contiguous = False
            continue
        want = normalise(line)
        if contiguous:
            assert position < len(actual), f"README quotes {line!r} past the end of the output"
            assert actual[position] == want, (
                f"README quotes {line!r}, run shows {actual[position]!r}"
            )
            position += 1
            continue
        assert want in actual[position:], f"README quotes {line!r}, not in a fresh run"
        position = actual.index(want, position) + 1
        contiguous = True


def test_root_readme_quotes_a_fresh_demo_run(demo_run: DemoRun) -> None:
    actual = [normalise(line) for line in demo_run.transcript.splitlines()]
    assert_in_order(quoted_demo_output(), actual)


def test_assert_in_order_rejects_invented_lines() -> None:
    actual = ["a", "b", "c", "d"]
    assert_in_order(["a", "b", TRIM, "d"], actual)
    with pytest.raises(AssertionError):
        assert_in_order(["a", "c"], actual)
    with pytest.raises(AssertionError):
        assert_in_order(["a", TRIM, "x"], actual)


def test_readme_workflow_matches_docs_ci() -> None:
    ci = [body for lang, body in blocks(ROOT / "docs" / "ci.md") if lang == "yaml"]
    readme = [body for lang, body in blocks(README) if lang == "yaml"]
    assert readme == ci[:1]


def test_normalise_hides_paths_hashes_and_timings() -> None:
    line = "latency_ms: base 285.6 ms, cases a84c01cdda04 in /tmp/kasauti-demo-x1/head  "
    assert normalise(line) == "latency_ms: base <n> ms, cases <hash> in <tmp>"
