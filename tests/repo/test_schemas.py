"""Published JSON Schemas: generated from the models, committed, and never drifting."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import jsonschema
import pytest
import yaml

from kasauti.models import SCHEMA_VERSION

SCHEMA_FILES = ["kasauti.config.schema.json", "case.schema.json", "run.schema.json"]


def _committed(root: Path, name: str) -> dict[str, Any]:
    with (root / "schemas" / name).open(encoding="utf-8") as fh:
        data: dict[str, Any] = json.load(fh)
    return data


def test_build_returns_the_three_published_files(export_schemas: ModuleType) -> None:
    assert sorted(export_schemas.build_schemas()) == sorted(SCHEMA_FILES)


@pytest.mark.parametrize("name", SCHEMA_FILES)
def test_committed_schema_matches_the_models(
    root: Path, name: str, export_schemas: ModuleType
) -> None:
    expected = export_schemas.render(export_schemas.build_schemas()[name])
    path = root / "schemas" / name
    actual = path.read_bytes().decode("utf-8")
    assert actual == expected, (
        f"schemas/{name} has drifted from the models. "
        "Run `uv run python scripts/export_schemas.py` and commit the result."
    )


@pytest.mark.parametrize("name", SCHEMA_FILES)
def test_rendering_is_deterministic_sorted_and_lf(name: str, export_schemas: ModuleType) -> None:
    schema = export_schemas.build_schemas()[name]
    first = export_schemas.render(schema)
    assert first == export_schemas.render(export_schemas.build_schemas()[name])
    assert "\r" not in first
    assert first.endswith("}\n")
    assert first == json.dumps(json.loads(first), indent=2, sort_keys=True) + "\n"


@pytest.mark.parametrize("name", SCHEMA_FILES)
def test_schemas_are_valid_draft_2020_12(root: Path, name: str) -> None:
    schema = _committed(root, name)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    jsonschema.Draft202012Validator.check_schema(schema)


def test_fixture_config_validates(root: Path) -> None:
    with (root / "fixtures" / "kasauti.yaml").open(encoding="utf-8") as fh:
        config = yaml.safe_load(fh)
    jsonschema.validate(config, _committed(root, "kasauti.config.schema.json"))


def test_fixture_cases_validate(root: Path) -> None:
    schema = _committed(root, "case.schema.json")
    with (root / "fixtures" / "toy_cases.jsonl").open(encoding="utf-8") as fh:
        lines = [line for line in fh if line.strip()]
    assert lines
    for line in lines:
        jsonschema.validate(json.loads(line), schema)


def test_fixture_runs_validate(root: Path) -> None:
    schema = _committed(root, "run.schema.json")
    runs = sorted((root / "fixtures" / "runs").glob("*.json"))
    assert runs
    for run in runs:
        with run.open(encoding="utf-8") as fh:
            jsonschema.validate(json.load(fh), schema)


def test_config_schema_accepts_extra_check_keys_as_params(root: Path) -> None:
    """``CheckSpec`` folds unknown keys into ``params``, so the schema must allow them."""
    config = {
        "suites": [
            {
                "name": "s",
                "target": {"type": "command", "run": "python t.py"},
                "cases": "cases.jsonl",
                "checks": [{"check": "number_within", "field": "total", "tolerance": 1}],
            }
        ]
    }
    jsonschema.validate(config, _committed(root, "kasauti.config.schema.json"))


def test_config_schema_pins_the_schema_version(root: Path) -> None:
    schema = _committed(root, "kasauti.config.schema.json")
    bad = {"schema_version": SCHEMA_VERSION + 1, "suites": []}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, schema)


def test_case_schema_rejects_unknown_keys(root: Path) -> None:
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"id": "a", "input": {}, "bogus": 1}, _committed(root, "case.schema.json")
        )


def test_check_mode_reports_drift(tmp_path: Path, export_schemas: ModuleType) -> None:
    (tmp_path / "case.schema.json").write_text("{}\n", encoding="utf-8", newline="\n")
    stale = export_schemas.stale_files(tmp_path)
    assert "case.schema.json" in stale
    assert "run.schema.json" in stale


def test_write_then_check_is_clean(tmp_path: Path, export_schemas: ModuleType) -> None:
    export_schemas.write_schemas(tmp_path)
    assert export_schemas.stale_files(tmp_path) == []
    raw = (tmp_path / "run.schema.json").read_bytes()
    assert b"\r\n" not in raw


def test_cli_check_exits_zero_on_the_repo(root: Path) -> None:
    script = root / "scripts" / "export_schemas.py"
    done = subprocess.run(
        [sys.executable, str(script), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def test_main_check_fails_on_a_stale_directory(tmp_path: Path, export_schemas: ModuleType) -> None:
    assert export_schemas.main(["--check", "--out", str(tmp_path)]) == 1
    assert export_schemas.main(["--out", str(tmp_path)]) == 0
    assert export_schemas.main(["--check", "--out", str(tmp_path)]) == 0
