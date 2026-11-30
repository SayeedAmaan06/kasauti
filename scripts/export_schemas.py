"""Generate the published JSON Schemas in ``schemas/`` from the pydantic models.

Usage::

    uv run python scripts/export_schemas.py          # write schemas/
    uv run python scripts/export_schemas.py --check  # exit 1 when schemas/ has drifted

Output is deterministic: keys sorted, two-space indent, UTF-8, LF line endings.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from kasauti.models import SCHEMA_VERSION, Case, KasautiConfig, Model, RunResult

log = logging.getLogger("kasauti.scripts.export_schemas")

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS_DIR = ROOT / "schemas"
DRAFT = "https://json-schema.org/draft/2020-12/schema"

# Published file name, model, title.
TARGETS: tuple[tuple[str, type[Model], str], ...] = (
    ("kasauti.config.schema.json", KasautiConfig, "kasauti.yaml"),
    ("case.schema.json", Case, "Kasauti case (one line of a cases .jsonl file)"),
    ("run.schema.json", RunResult, "Kasauti run file"),
)


def _allow_check_params(schema: dict[str, Any]) -> None:
    """``CheckSpec`` folds unknown keys into ``params``: the schema must accept them."""
    check = schema.get("$defs", {}).get("CheckSpec")
    if check is not None:
        check["additionalProperties"] = True


def _pin_schema_version(schema: dict[str, Any]) -> None:
    """Files carrying ``schema_version`` must name the one this release reads."""
    holders = [schema, *schema.get("$defs", {}).values()]
    for holder in holders:
        prop = holder.get("properties", {}).get("schema_version")
        if prop is not None:
            prop["const"] = SCHEMA_VERSION


def build_schema(model: type[Model], title: str) -> dict[str, Any]:
    """Build one schema. The pydantic output is post-processed on a fresh dict."""
    schema = json.loads(json.dumps(model.model_json_schema(mode="validation")))
    _allow_check_params(schema)
    _pin_schema_version(schema)
    schema["$schema"] = DRAFT
    schema["title"] = title
    result: dict[str, Any] = schema
    return result


def build_schemas() -> dict[str, dict[str, Any]]:
    """Every published schema, keyed by file name."""
    return {name: build_schema(model, title) for name, model, title in TARGETS}


def render(schema: dict[str, Any]) -> str:
    """The exact text written to disk."""
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_schemas(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, schema in build_schemas().items():
        (out_dir / name).write_text(render(schema), encoding="utf-8", newline="\n")


def stale_files(out_dir: Path) -> list[str]:
    """Names of schema files that are missing or differ from the models."""
    stale: list[str] = []
    for name, schema in build_schemas().items():
        path = out_dir / name
        if not path.is_file() or path.read_bytes().decode("utf-8") != render(schema):
            stale.append(name)
    return stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--check", action="store_true", help="fail when files have drifted")
    parser.add_argument("--out", type=Path, default=SCHEMAS_DIR, help="output directory")
    args = parser.parse_args(argv)
    out_dir: Path = args.out
    if not args.check:
        write_schemas(out_dir)
        log.info("wrote %d schemas to %s", len(TARGETS), out_dir)
        return 0
    stale = stale_files(out_dir)
    if stale:
        sys.stderr.write(
            f"schemas out of date: {', '.join(stale)}. "
            "Run `uv run python scripts/export_schemas.py` and commit the result.\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.exit(main())
