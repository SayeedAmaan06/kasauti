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
