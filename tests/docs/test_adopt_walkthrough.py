"""Follow ``docs/adopt.md`` mechanically, the way a reader would.

``kasauti init`` writes the pack template, each documented fragment is merged into
the suite by the rules in "How to apply a fragment" (lists append, mappings merge
key by key, any other key must be new), and ``kasauti validate`` must accept the
result. Nothing the template shipped with may be lost on the way.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner, Result

from kasauti.cli import app
from kasauti.config import ConfigError, duplicate_keys, load_config


def _docs_helpers() -> ModuleType:
    """``test_adoption_docs`` loaded by path: test modules are not a package here."""
    path = Path(__file__).with_name("test_adoption_docs.py")
    spec = importlib.util.spec_from_file_location("kasauti_docs_helpers", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


_helpers = _docs_helpers()
ADOPT: Path = _helpers.ADOPT
Block = _helpers.Block
fenced_blocks = _helpers.fenced_blocks

PACK = "classification"
SUITE = "tickets"


def invoke(*args: str) -> Result:
    return CliRunner().invoke(app, list(args), catch_exceptions=False)


class FragmentClash(AssertionError):
    """A fragment repeats a key the suite already has with a plain value."""


def merge(suite: dict[str, Any], fragment: dict[str, Any], where: str = "") -> dict[str, Any]:
    """The page's merge rule. Returns a new mapping; ``suite`` is left alone."""
    merged = copy.deepcopy(suite)
    for key, value in fragment.items():
        here = f"{where}.{key}" if where else key
        if key not in merged:
            merged[key] = copy.deepcopy(value)
        elif isinstance(merged[key], list) and isinstance(value, list):
            merged[key] = [*merged[key], *copy.deepcopy(value)]
        elif isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = merge(merged[key], value, here)
        else:
            raise FragmentClash(f"the fragment repeats {here!r}, which the suite already has")
    return merged


def _blocks(marker: str) -> list[Block]:
    return [b for b in fenced_blocks(ADOPT) if b.marker == marker]


def _section_blocks(heading: str, marker: str) -> list[Block]:
    """Blocks of one ``## Level N`` section, by the line the section starts on."""
    lines = ADOPT.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"## {heading}")) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("## ")), len(lines))
    return [b for b in _blocks(marker) if start < b.line <= end]


def _init(tmp_path: Path) -> Path:
    project = tmp_path / "eval"
    result = invoke("init", "--pack", PACK, "--dir", str(project))
    assert result.exit_code == 0, result.output
    return project


def _suite(config: dict[str, Any]) -> dict[str, Any]:
    suites = [s for s in config["suites"] if s["name"] == SUITE]
    assert len(suites) == 1
    found: dict[str, Any] = suites[0]
    return found


def _apply(config_path: Path, fragments: list[Block]) -> dict[str, Any]:
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    suite = _suite(config)
    for block in fragments:
        suite = merge(suite, yaml.safe_load(block.text), block.where)
    config["suites"] = [suite if s["name"] == SUITE else s for s in config["suites"]]
    text = yaml.safe_dump(config, sort_keys=False, allow_unicode=True)
    config_path.write_bytes(text.encode("utf-8"))
    return config


def _validate(config_path: Path) -> None:
    node = yaml.compose(config_path.read_text(encoding="utf-8"), Loader=yaml.SafeLoader)
    assert node is not None
    assert duplicate_keys(node) == []
    result = invoke("validate", "--config", str(config_path))
    assert result.exit_code == 0, result.output
    assert result.output.strip().endswith("valid")


def _shipped(template: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    suite = _suite(template)
    return suite["checks"], suite["gate"]["metrics"]


def _assert_nothing_lost(config: dict[str, Any], template: dict[str, Any]) -> None:
    checks, metrics = _shipped(template)
    suite = _suite(config)
    for check in checks:
        assert check in suite["checks"], f"the template's check {check} was lost"
    for metric, rule in metrics.items():
        kept = suite["gate"]["metrics"].get(metric, {})
        assert {k: kept.get(k) for k in rule} == rule, f"the template's gate on {metric} changed"


def _level0(project: Path) -> tuple[Path, dict[str, Any]]:
    """Level 0 as written: safety case, perturb, merge the fragment, validate."""
    config_path = project / "kasauti.yaml"
    for block in _section_blocks("Level 0", "case"):
        with (project / "cases.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(block.text)
    out = invoke(
        "perturb", "--suite", SUITE, "--ops", "typos,casing,ticket_greeting",
        "--out", str(project / "cases.inv.jsonl"), "--seed", "0", "--config", str(config_path),
    )  # fmt: skip
    assert out.exit_code == 0, out.output
    fragments = _section_blocks("Level 0", "fragment")
    assert len(fragments) == 1
    return config_path, _apply(config_path, fragments)


def test_level_0_followed_literally_validates_and_keeps_the_template(tmp_path: Path) -> None:
    project = _init(tmp_path)
    template = yaml.safe_load((project / "kasauti.yaml").read_text(encoding="utf-8"))
    config_path, config = _level0(project)
    _validate(config_path)
    _assert_nothing_lost(config, template)
    suite = _suite(config)
    assert "invariance" in suite["gate"]["metrics"]
    assert {c.get("metric") for c in suite["checks"]} >= {"accuracy", "security_label"}
    loaded = load_config(config_path).suite(SUITE)
    assert loaded.invariance is not None


def test_level_2_merged_on_level_0_still_validates(tmp_path: Path) -> None:
    project = _init(tmp_path)
    template = yaml.safe_load((project / "kasauti.yaml").read_text(encoding="utf-8"))
    config_path, _ = _level0(project)
    for block in _section_blocks("Level 2", "rubric"):
        (project / "rubric.yaml").write_bytes(block.text.encode("utf-8"))
    config = _apply(config_path, _section_blocks("Level 2", "fragment"))
    _validate(config_path)
    _assert_nothing_lost(config, template)
    rule = load_config(config_path).suite(SUITE).gate.metrics["accuracy"]
    assert rule.min_pass_k is not None
    assert rule.min_consistency is not None


def test_pasting_a_fragment_below_the_suite_is_refused(tmp_path: Path) -> None:
    """What the reviewer did: paste instead of merge. It used to validate silently."""
    project = _init(tmp_path)
    config_path = project / "kasauti.yaml"
    fragment = _section_blocks("Level 0", "fragment")[0].text
    pasted = "".join(f"    {line}\n" for line in fragment.splitlines())
    original = config_path.read_text(encoding="utf-8")
    config_path.write_bytes((original + pasted).encode("utf-8"))
    with pytest.raises(ConfigError, match=r"duplicate key 'checks'"):
        load_config(config_path)
    result = invoke("validate", "--config", str(config_path))
    assert result.exit_code == 2
    assert "duplicate key 'gate'" in result.output


def test_merge_appends_lists_merges_mappings_and_refuses_repeats() -> None:
    suite = {"checks": [{"check": "a"}], "gate": {"metrics": {"x": {"min": 1.0}}}}
    merged = merge(suite, {"checks": [{"check": "b"}], "gate": {"metrics": {"y": {"min": 0.5}}}})
    assert [c["check"] for c in merged["checks"]] == ["a", "b"]
    assert set(merged["gate"]["metrics"]) == {"x", "y"}
    assert suite["checks"] == [{"check": "a"}]
    with pytest.raises(FragmentClash, match=r"gate\.metrics\.x\.min"):
        merge(suite, {"gate": {"metrics": {"x": {"min": 0.2}}}})


def test_the_case_line_is_one_json_object() -> None:
    blocks = _section_blocks("Level 0", "case")
    assert len(blocks) == 1
    assert json.loads(blocks[0].text)["tier"] == "safety"
