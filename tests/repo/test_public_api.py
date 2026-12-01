"""Public surface: a change to it needs a version bump and a regenerated lock."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import kasauti
from kasauti import models

CONFIG_MODELS = [
    models.KasautiConfig,
    models.SuiteConfig,
    models.TargetSpec,
    models.CheckSpec,
    models.GateSpec,
    models.MetricGate,
    models.Case,
]


def _lock(root: Path) -> dict[str, Any]:
    with (root / "docs" / "public-api.lock.json").open(encoding="utf-8") as fh:
        data: dict[str, Any] = json.load(fh)
    return data


def test_committed_lock_matches_the_code(root: Path, public_api: ModuleType) -> None:
    problems = public_api.check_lock(_lock(root), public_api.compute_surface(), kasauti.__version__)
    assert problems == [], "\n".join(problems)


def test_lock_file_is_rendered_canonically(root: Path, public_api: ModuleType) -> None:
    raw = (root / "docs" / "public-api.lock.json").read_bytes().decode("utf-8")
    assert raw == public_api.render_lock(_lock(root)["surface"], _lock(root)["kasauti_version"])
    assert "\r" not in raw


def test_surface_covers_models_protocols_and_version(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    assert surface["models"]["Case"]["fields"]["id"] == {"required": True, "type": "str"}
    assert surface["models"]["Case"]["fields"]["cluster"] == {
        "required": False,
        "type": "str | None",
    }
    assert surface["models"]["TraceEvent"]["fields"]["kind"]["type"] == (
        "Literal['llm_call', 'tool_call', 'approval', 'write']"
    )
    assert "call" in surface["protocols"]["Target"]
    assert "name" in surface["protocols"]["Check"]
    assert surface["constants"]["SCHEMA_VERSION"] == models.SCHEMA_VERSION
    assert "to_otel" in surface["otel"]


def test_surface_is_deterministic(public_api: ModuleType) -> None:
    assert public_api.compute_surface() == public_api.compute_surface()


def _changed(surface: dict[str, Any]) -> dict[str, Any]:
    changed: dict[str, Any] = json.loads(json.dumps(surface))
    changed["models"]["Case"]["fields"]["weight"] = {"required": False, "type": "float"}
    return changed


def test_surface_change_without_bump_fails_and_says_bump(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    lock = {"kasauti_version": "0.1.0", "surface": surface}
    problems = public_api.check_lock(lock, _changed(surface), "0.1.0")
    assert len(problems) == 1
    message = problems[0]
    assert "Case.weight" in message
    assert "bump" in message
    assert "kasauti.__version__" in message
    assert "scripts/public_api.py --write" in message


def test_surface_change_with_bump_but_stale_lock_asks_to_regenerate(
    public_api: ModuleType,
) -> None:
    surface = public_api.compute_surface()
    lock = {"kasauti_version": "0.1.0", "surface": surface}
    problems = public_api.check_lock(lock, _changed(surface), "0.2.0")
    assert len(problems) == 1
    assert "bump" not in problems[0]
    assert "scripts/public_api.py --write" in problems[0]


def test_version_going_backwards_fails(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    lock = {"kasauti_version": "0.2.0", "surface": surface}
    problems = public_api.check_lock(lock, _changed(surface), "0.1.0")
    assert problems
    assert "bump" in problems[0]


def test_version_order_handles_prereleases(public_api: ModuleType) -> None:
    key = public_api.version_key
    assert key("0.2.0rc1") < key("0.2.0") < key("0.2.1") < key("0.10.0")
    assert key("0.2.0a1") < key("0.2.0b1") < key("0.2.0rc1")
    with pytest.raises(ValueError, match="unsupported version"):
        key("0.2")


def test_moving_from_prerelease_to_final_counts_as_bump(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    lock = {"kasauti_version": "0.2.0rc1", "surface": surface}
    problems = public_api.check_lock(lock, _changed(surface), "0.2.0")
    assert "bump" not in problems[0]


def test_bump_without_surface_change_needs_only_a_regenerated_lock(
    public_api: ModuleType,
) -> None:
    surface = public_api.compute_surface()
    lock = {"kasauti_version": "0.1.0", "surface": surface}
    problems = public_api.check_lock(lock, surface, "0.1.1")
    assert len(problems) == 1
    assert "scripts/public_api.py --write" in problems[0]


def test_removed_key_is_named(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    smaller = json.loads(json.dumps(surface))
    del smaller["protocols"]["Target"]["aclose"]
    problems = public_api.check_lock(
        {"kasauti_version": "0.1.0", "surface": surface}, smaller, "0.1.0"
    )
    assert "Target.aclose" in problems[0]


def test_main_write_then_check(tmp_path: Path, public_api: ModuleType) -> None:
    lock = tmp_path / "lock.json"
    assert public_api.main(["--check", "--lock", str(lock)]) == 1
    assert public_api.main(["--write", "--lock", str(lock)]) == 0
    assert public_api.main(["--check", "--lock", str(lock)]) == 0


def test_surface_covers_function_signatures(public_api: ModuleType) -> None:
    functions = public_api.compute_surface()["functions"]
    load = functions["kasauti.config.load_config"]
    assert load["returns"] == "KasautiConfig"
    assert load["parameters"][0] == {
        "name": "path",
        "kind": "POSITIONAL_OR_KEYWORD",
        "annotation": "Path",
        "default": None,
    }
    assert load["parameters"][1]["kind"] == "KEYWORD_ONLY"
    assert load["parameters"][1]["default"] == "None"
    assert functions["kasauti.judge.calibration.calibrate"]["async"] is True


def test_surface_covers_the_command_line(public_api: ModuleType) -> None:
    cli = public_api.compute_surface()["cli"]
    assert {"kasauti run", "kasauti ci", "kasauti judge calibrate", "kasauti init"} <= set(cli)
    assert cli["kasauti run"]["--suite"] == {"default": None, "required": True}
    assert cli["kasauti run"]["--split"] == {"default": "'dev'", "required": False}
    assert cli["kasauti ci"]["--out-dir"]["default"] == "'.kasauti/out'"
    assert "--comment/--no-comment" in cli["kasauti ci"]
    assert cli["kasauti"]["-v/--verbose"]["default"] == "False"


def test_defaults_and_annotations_are_os_and_version_neutral(public_api: ModuleType) -> None:
    import asyncio
    import inspect
    from pathlib import PureWindowsPath

    assert public_api._default_text(PureWindowsPath("a") / "b") == "'a/b'"
    assert public_api._default_text(asyncio.sleep).endswith(".sleep")
    assert "0x" not in public_api._default_text(asyncio.sleep)
    assert public_api._default_text(inspect.Parameter.empty) is None
    text = public_api.annotation_text
    assert text("typing.Optional[int]") == "int | None"
    assert text("collections.abc.Mapping[str ,  int]") == "Mapping[str, int]"
    assert text(inspect.Parameter.empty) is None


def test_unstable_defaults_and_evaluated_annotations_fail_loudly(public_api: ModuleType) -> None:
    class Sentinel:
        pass

    assert public_api._default_text(Sentinel()) == "None"
    assert public_api._default_text(frozenset({"b", "a"})) == "['a', 'b']"
    with pytest.raises(ValueError, match="no stable text"):
        public_api._default_text(object())

    def evaluated(x: int) -> None:  # annotations evaluated by hand below
        del x

    evaluated.__annotations__ = {"x": int, "return": None}
    with pytest.raises(ValueError, match="postponed annotations"):
        public_api.signature_of(evaluated)


def _with_changed_signature(surface: dict[str, Any]) -> dict[str, Any]:
    changed: dict[str, Any] = json.loads(json.dumps(surface))
    changed["functions"]["kasauti.loader.load_cases"]["parameters"][1]["default"] = "'holdout'"
    return changed


def test_signature_change_without_bump_fails_and_says_bump(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    lock = {"kasauti_version": "0.1.0", "surface": surface}
    problems = public_api.check_lock(lock, _with_changed_signature(surface), "0.1.0")
    assert len(problems) == 1
    assert "kasauti.loader.load_cases" in problems[0]
    assert "bump" in problems[0]
    assert "scripts/public_api.py --write" in problems[0]


def test_flag_change_without_bump_fails_and_says_bump(public_api: ModuleType) -> None:
    surface = public_api.compute_surface()
    changed: dict[str, Any] = json.loads(json.dumps(surface))
    changed["cli"]["kasauti run"]["--split"]["default"] = "'holdout'"
    del changed["cli"]["kasauti ci"]["--pr"]
    problems = public_api.check_lock(
        {"kasauti_version": "0.1.0", "surface": surface}, changed, "0.1.0"
    )
    assert len(problems) == 1
    assert "kasauti run.--split" in problems[0]
    assert "kasauti ci.--pr" in problems[0]
    assert "bump" in problems[0]


EXPORTED_ROW = re.compile(r"^\| `(kasauti[\w.<>]*)` \| (.+) \|$", flags=re.MULTILINE)
BUILTIN_PACKS = ("agent", "classification", "extraction", "generation")


def _exported_names(root: Path) -> list[tuple[str, str]]:
    """``(module, name)`` for every backticked name in the "Exported names" table."""
    doc = (root / "docs" / "public-api.md").read_text(encoding="utf-8")
    section = doc.split("## Exported names", 1)[1].split("\n## ", 1)[0]
    pairs: list[tuple[str, str]] = []
    for module, cell in EXPORTED_ROW.findall(section):
        modules = (
            [module.replace("<name>", p) for p in BUILTIN_PACKS] if "<name>" in module else [module]
        )
        pairs += [(m, n) for m in modules for n in re.findall(r"`([A-Za-z_][\w]*)`", cell)]
    return pairs


def test_every_exported_name_imports(root: Path) -> None:
    import importlib

    pairs = _exported_names(root)
    assert len(pairs) > 80
    missing = [f"{m}.{n}" for m, n in pairs if not hasattr(importlib.import_module(m), n)]
    assert missing == [], f"documented but not importable: {missing}"


def test_no_name_is_still_marked_planned(root: Path) -> None:
    doc = (root / "docs" / "public-api.md").read_text(encoding="utf-8")
    assert "planned" not in doc.lower()


def test_every_documented_function_is_locked(root: Path, public_api: ModuleType) -> None:
    import importlib
    import inspect

    locked = set(public_api.compute_surface()["functions"])
    functions = [
        f"{m}.{n}"
        for m, n in _exported_names(root)
        if inspect.isfunction(getattr(importlib.import_module(m), n))
        and m not in {"kasauti.otel", "kasauti.cli"}
    ]
    unlocked = sorted(set(functions) - locked)
    assert unlocked == [], f"documented functions missing from FUNCTIONS: {unlocked}"
    undocumented = sorted(locked - set(functions))
    assert undocumented == [], f"FUNCTIONS not in the Exported names table: {undocumented}"


def test_every_module_map_name_is_documented(root: Path) -> None:
    """Every public name the AGENTS.md module map promises is in the Exported names table."""
    agents = (root / "AGENTS.md").read_text(encoding="utf-8")
    table = agents.split("## Module map", 1)[1].split("\n## ", 1)[0]
    documented = set(_exported_names(root))
    promised: list[tuple[str, str]] = []
    for cell in re.findall(r"^\|[^|]+\|[^|]+\| (.+) \|$", table, flags=re.MULTILINE):
        for ref in re.findall(r"`([^`]+)`", cell):
            path = ref.partition("(")[0].strip()
            if not path.startswith("kasauti.") or "<name>" in path:
                continue
            if ".{" in path:
                module, names = path.split(".{")
                promised += [(module, n.strip()) for n in names.rstrip("}").split(",")]
            else:
                module, _, name = path.rpartition(".")
                promised.append((module, name))
    missing = sorted(f"{m}.{n}" for m, n in promised if (m, n) not in documented)
    assert promised
    assert missing == [], f"module-map names missing from docs/public-api.md: {missing}"


@pytest.mark.parametrize("model", CONFIG_MODELS, ids=lambda m: m.__name__)
def test_every_config_key_is_documented(root: Path, model: type[models.Model]) -> None:
    doc = (root / "docs" / "public-api.md").read_text(encoding="utf-8")
    missing = [name for name in model.model_fields if f"`{name}`" not in doc]
    assert missing == [], f"{model.__name__} keys missing from docs/public-api.md: {missing}"


def test_doc_has_the_four_sections(root: Path) -> None:
    doc = (root / "docs" / "public-api.md").read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", doc, flags=re.MULTILINE)
    for wanted in ("Config keys", "File formats", "Exported names", "CLI flags"):
        assert any(h.startswith(wanted) for h in headings), wanted
