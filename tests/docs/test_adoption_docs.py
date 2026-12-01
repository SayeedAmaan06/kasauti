"""The adoption docs say only what the code does.

Every YAML block in the adoption docs carries a marker comment on the line before
its fence:

- ``<!-- kasauti-doc: full-config -->``: a whole ``kasauti.yaml``. It must validate
  with ``KasautiConfig.model_validate``, pass ``check_config`` against a scratch
  directory holding the files it names, and build every check it lists.
- ``<!-- kasauti-doc: fragment -->``: suite keys to add to an existing suite. Merged
  onto a minimal suite, it must validate as a ``SuiteConfig`` and build its checks.
  ``test_adopt_walkthrough.py`` also merges the ``docs/adopt.md`` fragments onto the
  pack template the page starts from.
- ``<!-- kasauti-doc: workflow -->``: the caller workflow, which must be the one in
  ``docs/ci.md`` word for word, except for the suite name.
- ``<!-- kasauti-doc: case -->``, ``rubric`` and ``labels``: a case line, a rubric and a
  labels file, each of which must load with the loader Kasauti uses for it.

Every ``kasauti <command>`` in a code span or block must be in the frozen command
list in ``AGENTS.md``, with only flags the command line in ``kasauti.cli`` accepts for
it. No ``run:`` line may start with a bare ``python``. Check names (``check:`` keys,
the ``Check`` column of a table, "`name` check" in prose) and perturbation operators
(``--ops``, ``ops:``, the ``Operators`` column, "`name` operator") must exist in the
registries. No doc may hold a string shaped like a PAN or a GSTIN.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from kasauti.checks.registry import CHECKS, build_check
from kasauti.checks.trace import PRESETS
from kasauti.config import check_config, load_config
from kasauti.judge.labels import load_labels
from kasauti.judge.rubric import load_rubric
from kasauti.models import Case, CheckSpec, SuiteConfig
from kasauti.packs.registry import load_packs
from kasauti.perturb.model_ops import MODEL_OPERATORS
from kasauti.perturb.operators import OPERATORS
from kasauti.protocols import Check
from kasauti.wiring import JUDGE, ClientPool, judge_class

ROOT = Path(__file__).resolve().parents[2]
ADOPT = ROOT / "docs" / "adopt.md"
NOTES = {
    "dhanvam": ROOT / "docs" / "adoption" / "dhanvam.md",
    "ca-workflow-agent": ROOT / "docs" / "adoption" / "ca-workflow-agent.md",
    "zuno": ROOT / "docs" / "adoption" / "zuno.md",
}
INDEX = ROOT / "docs" / "adoption" / "README.md"
DOCS = [ADOPT, INDEX, *NOTES.values()]
DOC_IDS = [p.relative_to(ROOT).as_posix() for p in DOCS]

MARKER = re.compile(r"<!--\s*kasauti-doc:\s*([a-z-]+)\s*-->")
MARKERS = frozenset({"full-config", "fragment", "workflow", "case", "rubric", "labels"})
CODE_SPAN = re.compile(r"`([^`\n]+)`")
COMMAND = re.compile(r"(?<![\w./\-\[])kasauti ([a-z]+)(?: (calibrate))?\b([^`\n]*)")
FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z-]*)")
PROSE_CHECK = re.compile(r"`([a-z][a-z0-9_]*)` checks?\b")
PROSE_OPERATOR = re.compile(r"`([a-z][a-z0-9_]*(?::[A-Za-z]+)?)` operators?\b")
OPS_FLAG = re.compile(r"--ops ([A-Za-z0-9_:,]+)")


@dataclass(frozen=True)
class Block:
    path: Path
    line: int
    lang: str
    marker: str | None
    text: str

    @property
    def where(self) -> str:
        return f"{self.path.relative_to(ROOT).as_posix()}:{self.line}"


def _read(path: Path) -> str:
    assert path.is_file(), f"{path.relative_to(ROOT).as_posix()} is missing"
    return path.read_text(encoding="utf-8")


def fenced_blocks(path: Path) -> list[Block]:
    """Every fenced block of ``path``, with the marker comment on the line before it."""
    lines = _read(path).splitlines()
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if not stripped.startswith("```"):
            i += 1
            continue
        lang = stripped[3:].strip()
        previous = next((ln.strip() for ln in reversed(lines[:i]) if ln.strip()), "")
        found = MARKER.fullmatch(previous)
        end = i + 1
        while end < len(lines) and lines[end].strip() != "```":
            end += 1
        assert end < len(lines), f"{path}:{i + 1}: unclosed code fence"
        body = "\n".join(lines[i + 1 : end]) + "\n"
        blocks.append(Block(path, i + 1, lang, found.group(1) if found else None, body))
        i = end + 1
    return blocks


def prose(path: Path) -> str:
    """The text of ``path`` outside fenced blocks."""
    return re.sub(r"```.*?```", "", _read(path), flags=re.DOTALL)


def code_texts(path: Path) -> Iterator[str]:
    """Inline code spans and fenced blocks: where commands are written."""
    yield from CODE_SPAN.findall(prose(path))
    for block in fenced_blocks(path):
        yield from block.text.splitlines()


# --------------------------------------------------------------------------
# Registries
# --------------------------------------------------------------------------


@cache
def pack_checks() -> dict[str, type[Check]]:
    merged: dict[str, type[Check]] = {}
    for pack in load_packs().values():
        merged.update(pack.checks())
    return merged


@cache
def known_checks() -> frozenset[str]:
    return frozenset(CHECKS) | frozenset(pack_checks()) | {JUDGE}


def judge_extra(root: Path) -> dict[str, type[Check]]:
    """The ``judge`` check as ``kasauti validate`` builds it: no API key needed."""
    return {JUDGE: judge_class(root, None, ClientPool())}


@cache
def known_operators() -> frozenset[str]:
    names = set(OPERATORS) | set(MODEL_OPERATORS)
    for pack in load_packs().values():
        names |= set(pack.perturbations())
    return frozenset(names)


def assert_operator(name: str, where: str) -> None:
    base = name.partition(":")[0]
    assert base in known_operators(), f"{where}: unknown perturbation operator {name!r}"


def build_all(suite: SuiteConfig, where: str) -> None:
    packs = load_packs()
    if suite.pack is not None:
        assert suite.pack in packs, f"{where}: unknown pack {suite.pack!r}"
        extra = packs[suite.pack].checks()
    else:
        extra = {}
    for spec in suite.checks:
        build_check(spec, extra=extra, root=ROOT)
    if suite.invariance is not None:
        for op in suite.invariance.ops:
            assert_operator(op, where)


# --------------------------------------------------------------------------
# The frozen command line
# --------------------------------------------------------------------------


@cache
def frozen_commands() -> dict[str, frozenset[str]]:
    """Command (``judge calibrate`` as one) to its allowed flags, from AGENTS.md."""
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    section = text.split("**The command line (frozen", 1)[1]
    block = section.split("```", 2)[1]
    commands: dict[str, frozenset[str]] = {}
    for raw in block.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line.startswith("kasauti "):
            continue
        words = line.split()
        name = " ".join(words[1:3]) if words[1] == "judge" else words[1]
        flags = {f.split("/")[0] for f in FLAG.findall(line)}
        flags |= {"--no-comment"} if "--comment/--no-comment" in line else set()
        commands[name] = frozenset(flags | {"--config"})
    assert "`kasauti run` and `kasauti ci` take `--cache-dir DIR`" in text
    for name in ("run", "ci"):
        commands[name] = commands[name] | {"--cache-dir"}
    cli = cli_options()
    return {name: flags | cli.get(name, frozenset()) for name, flags in commands.items()}


@cache
def cli_options() -> dict[str, frozenset[str]]:
    """Command (``judge calibrate`` as one) to every option ``kasauti.cli`` accepts."""
    import typer.main

    from kasauti.cli import app

    found: dict[str, frozenset[str]] = {}
    stack: list[tuple[str, Any]] = [("", typer.main.get_command(app))]
    while stack:
        path, command = stack.pop()
        opts = {o for p in command.params for o in (*p.opts, *p.secondary_opts)}
        found[path] = frozenset(o for o in opts if o.startswith("--"))
        stack += [(f"{path} {n}".strip(), c) for n, c in getattr(command, "commands", {}).items()]
    return found


def test_every_frozen_command_exists_in_the_cli() -> None:
    cli = cli_options()
    for name in frozen_commands():
        assert name in cli, f"AGENTS.md freezes 'kasauti {name}', which kasauti.cli lacks"
    assert "--threshold" in frozen_commands()["judge calibrate"]


def test_the_frozen_command_list_parses() -> None:
    commands = frozen_commands()
    assert set(commands) == {
        "init",
        "validate",
        "run",
        "compare",
        "gate",
        "report",
        "ci",
        "perturb",
        "power",
        "judge calibrate",
        "audit",
    }
    assert "--ops" in commands["perturb"]
    assert "--no-comment" in commands["ci"]


# --------------------------------------------------------------------------
# The tests over the docs
# --------------------------------------------------------------------------


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_every_yaml_block_is_marked(path: Path) -> None:
    for block in fenced_blocks(path):
        if block.lang in {"yaml", "yml"}:
            assert block.marker in MARKERS, f"{block.where}: yaml block needs a kasauti-doc marker"


def test_adopt_has_a_full_config_and_the_workflow() -> None:
    markers = [b.marker for b in fenced_blocks(ADOPT)]
    assert "full-config" in markers
    assert "workflow" in markers


@pytest.mark.parametrize("name", sorted(NOTES))
def test_each_note_has_a_full_config(name: str) -> None:
    assert any(b.marker == "full-config" for b in fenced_blocks(NOTES[name]))


def _scaffold(suite: SuiteConfig, root: Path) -> None:
    """Create the files a suite names, so ``check_config`` sees a complete project."""
    paths = [suite.cases, *(p.replace("**/", "").replace("*", "x") for p in suite.fingerprint)]
    if suite.invariance is not None:
        paths.append(suite.invariance.cases)
    for rel in paths:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8", newline="\n")


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_full_configs_validate(path: Path, tmp_path: Path) -> None:
    for i, block in enumerate(b for b in fenced_blocks(path) if b.marker == "full-config"):
        root = tmp_path / f"config{i}"
        root.mkdir()
        # load_config, not yaml.safe_load: it refuses a repeated key at any depth.
        config = load_config(_write(root / "kasauti.yaml", block.text))
        for suite in config.suites:
            _scaffold(suite, root)
            build_all(suite, block.where)
        problems = check_config(config, root, known_checks=known_checks())
        assert problems == [], f"{block.where}: {problems}"


BASE_SUITE: dict[str, Any] = {
    "name": "fragment",
    "target": {"type": "command", "run": "python target.py"},
    "cases": "cases.jsonl",
}


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_fragments_validate(path: Path) -> None:
    for block in fenced_blocks(path):
        if block.marker != "fragment":
            continue
        data = yaml.safe_load(block.text)
        assert isinstance(data, dict), f"{block.where}: a fragment is a mapping of suite keys"
        suite = SuiteConfig.model_validate({**BASE_SUITE, **data})
        packs = load_packs()
        extra = packs[suite.pack].checks() if suite.pack else pack_checks()
        # A judge reads its rubric file: test_adopt_walkthrough builds it beside the rubric.
        for spec in (s for s in suite.checks if s.check != JUDGE):
            build_check(spec, extra=extra, root=ROOT)
        if suite.invariance is not None:
            for op in suite.invariance.ops:
                assert_operator(op, block.where)


def _ci_workflow() -> str:
    text = (ROOT / "docs" / "ci.md").read_text(encoding="utf-8")
    return text.split("```yaml\n", 1)[1].split("```", 1)[0]


SUITE_INPUT = re.compile(r"with: \{suite: ([\w-]+)\}")


def _full_config_suites(path: Path) -> set[str]:
    names: set[str] = set()
    for block in fenced_blocks(path):
        if block.marker == "full-config":
            names |= {s["name"] for s in yaml.safe_load(block.text)["suites"]}
    return names


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_workflow_blocks_are_the_one_in_ci_md(path: Path) -> None:
    reference = _ci_workflow()
    reference_suite = SUITE_INPUT.search(reference)
    assert reference_suite is not None
    for block in fenced_blocks(path):
        if block.marker != "workflow":
            continue
        found = SUITE_INPUT.search(block.text)
        assert found is not None, f"{block.where}: no 'with: {{suite: NAME}}' line"
        assert found.group(1) in _full_config_suites(path), (
            f"{block.where}: suite {found.group(1)!r} is not a suite this page builds"
        )
        same = reference.replace(reference_suite.group(0), found.group(0))
        assert block.text == same, f"{block.where}: differs from docs/ci.md beyond the suite"


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_no_run_line_uses_a_bare_python(path: Path) -> None:
    for value, block in _yaml_values(path, "run"):
        assert not re.match(r"(python3?|py)(\s|$)", value), (
            f"{block.where}: write '{{python}}' instead of a bare python in {value!r}"
        )


def test_case_rubric_and_labels_blocks_load(tmp_path: Path) -> None:
    seen = {"case": 0, "rubric": 0, "labels": 0}
    for path in DOCS:
        for i, block in enumerate(fenced_blocks(path)):
            if block.marker not in seen:
                continue
            seen[block.marker] += 1
            if block.marker == "case":
                for line in block.text.splitlines():
                    Case.model_validate(json.loads(line))
            elif block.marker == "rubric":
                load_rubric(_write(tmp_path / f"r{i}.yaml", block.text))
            else:
                suffix = ".jsonl" if block.lang == "jsonl" else ".csv"
                labels = load_labels(_write(tmp_path / f"l{i}{suffix}", block.text))
                assert {lab.human for lab in labels} == {True, False}, block.where
    assert seen["case"] >= 1
    assert seen["rubric"] >= 1
    assert seen["labels"] >= 2


def _write(path: Path, text: str) -> Path:
    path.write_bytes(text.encode("utf-8"))
    return path


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_every_command_is_frozen(path: Path) -> None:
    commands = frozen_commands()
    seen = 0
    for text in code_texts(path):
        for match in COMMAND.finditer(text):
            name = " ".join(g for g in match.group(1, 2) if g)
            assert name in commands, f"{path.name}: unknown command 'kasauti {name}'"
            rest = re.split(r"\s(?:&&|\||;)\s|\bkasauti ", match.group(3))[0]
            unknown = set(FLAG.findall(rest)) - commands[name]
            assert not unknown, f"{path.name}: 'kasauti {name}' has no flag(s) {sorted(unknown)}"
            seen += 1
    if path in (ADOPT, *NOTES.values()):
        assert seen > 0, f"{path.name}: names no command at all"


def _table_column(text: str, headers: set[str]) -> Iterator[str]:
    """Backticked tokens in table columns whose header's first word is in ``headers``."""
    columns: list[int] = []
    in_table = False
    for line in text.splitlines():
        if not line.startswith("|"):
            columns, in_table = [], False
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if set("".join(cells)) <= set("-: "):
            continue  # the separator row
        if not in_table:
            in_table = True
            columns = [i for i, c in enumerate(cells) if c.lower().split(" ")[0] in headers]
            continue
        for i in columns:
            if i < len(cells):
                yield from CODE_SPAN.findall(cells[i])


def _yaml_values(path: Path, key: str) -> Iterator[tuple[str, Block]]:
    for block in fenced_blocks(path):
        if block.marker not in {"full-config", "fragment"}:
            continue
        stack: list[Any] = [yaml.safe_load(block.text)]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                value = node.get(key)
                values = value if isinstance(value, list) else [value]
                yield from ((v, block) for v in values if isinstance(v, str))
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_every_check_name_exists(path: Path) -> None:
    text = prose(path)
    names = [(n, path.name) for n in _table_column(text, {"check", "checks"})]
    names += [(n, path.name) for n in PROSE_CHECK.findall(text)]
    names += [(n, b.where) for n, b in _yaml_values(path, "check")]
    for name, where in names:
        assert name in known_checks(), f"{where}: unknown check {name!r}"


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
def test_every_operator_exists(path: Path) -> None:
    text = prose(path)
    names = [(n, path.name) for n in _table_column(text, {"operator", "operators"})]
    names += [(n, path.name) for n in PROSE_OPERATOR.findall(text)]
    names += [(n, b.where) for n, b in _yaml_values(path, "ops")]
    for line in code_texts(path):
        for group in OPS_FLAG.findall(line):
            # An all-capitals word is a usage placeholder (`--ops LIST`), not an operator.
            names += [(n, path.name) for n in group.split(",") if n and not n.isupper()]
    for name, where in names:
        assert_operator(name, where)


@pytest.mark.parametrize("name", sorted(NOTES))
def test_each_note_lists_ten_safety_cases_with_real_checks(name: str) -> None:
    text = prose(NOTES[name])
    section = text.split("## First ten safety cases", 1)
    assert len(section) == 2, f"{name}: no 'First ten safety cases' section"
    body = section[1].split("\n## ", 1)[0]
    rows = [
        ln
        for ln in body.splitlines()
        if re.match(r"\|\s*\d+\s*\|", ln)  # numbered table rows only
    ]
    assert len(rows) == 10, f"{name}: {len(rows)} safety cases, want 10"
    checks = list(_table_column(body, {"check", "checks"}))
    assert len(checks) >= 10
    assert set(checks) <= known_checks()


def test_adopt_covers_the_four_levels() -> None:
    headings = [ln for ln in _read(ADOPT).splitlines() if ln.startswith("## ")]
    for level in range(4):
        assert any(h.startswith(f"## Level {level}") for h in headings), f"no Level {level}"
    assert "SECURITY.md" in _read(ADOPT)


def _span_tokens(text: str, start: str, end: str) -> set[str]:
    flat = " ".join(text.split())
    found = re.search(re.escape(start) + r"(.*?)" + re.escape(end), flat)
    assert found is not None, f"no text between {start!r} and {end!r}"
    return set(CODE_SPAN.findall(found.group(1)))


def test_adopt_lists_exactly_the_core_checks_and_operators() -> None:
    text = prose(ADOPT)
    assert _span_tokens(text, "the core checks:", "Every suite can use") == set(CHECKS)
    operators = _span_tokens(text, "the core operators", "are model-backed")
    assert operators == set(OPERATORS) | set(MODEL_OPERATORS)


@pytest.mark.parametrize("path", DOCS, ids=DOC_IDS)
@pytest.mark.parametrize("kind", ["pan", "gstin"])
def test_no_real_looking_tax_ids(path: Path, kind: str) -> None:
    found = re.findall(PRESETS[kind], _read(path))
    assert not found, f"{path.name}: {len(found)} {kind}-shaped string(s); use a placeholder"


# --------------------------------------------------------------------------
# The extractors themselves
# --------------------------------------------------------------------------


def test_command_pattern_ignores_paths_and_package_names() -> None:
    assert not COMMAND.search("pip install 'kasauti[image]'")
    assert not COMMAND.search("SayeedAmaan06/kasauti/.github/workflows/gate.yml")
    found = COMMAND.search("kasauti judge calibrate --rubric r.yaml")
    assert found is not None
    assert found.group(1, 2) == ("judge", "calibrate")


def test_table_column_reads_the_named_column() -> None:
    table = "| # | Case | Check |\n| --- | --- | --- |\n| 1 | a `x` | `equals` |\n\nafter `y`\n"
    assert list(_table_column(table, {"check"})) == ["equals"]


def test_check_spec_params_are_collected() -> None:
    # The fragment test relies on unknown keys becoming params, as in kasauti.yaml.
    spec = CheckSpec.model_validate({"check": "regex", "pattern": "x"})
    assert spec.params == {"pattern": "x"}
