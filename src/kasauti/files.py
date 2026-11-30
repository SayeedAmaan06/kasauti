"""Files the command line reads and writes: run files, ``cmp.json`` and reports.

Every read failure becomes a :class:`CliError` with one line naming the file and
never its content: a run file holds model outputs, which may carry customer data.
"""

from __future__ import annotations

import json
import os
import secrets
import stat
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, Field, ValidationError, model_validator

from kasauti.models import (
    EXIT_ERROR,
    SCHEMA_VERSION,
    Comparison,
    GateSpec,
    Model,
    RunManifest,
    RunResult,
    UnsupportedSchemaVersion,
    check_schema_version,
)

M = TypeVar("M", bound=BaseModel)


class CliError(Exception):
    """A failure the command line reports as one line on stderr, with an exit code."""

    def __init__(self, message: str, exit_code: int = EXIT_ERROR) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class ComparisonFile(Model):
    """``cmp.json``: everything ``kasauti gate`` and ``kasauti report`` need, in one file.

    ``gate`` is the suite's gate spec at comparison time, so the verdict can be
    re-derived without the config; ``manifests`` has keys ``base`` and ``head``.
    """

    schema_version: int = SCHEMA_VERSION
    suite: str
    comparison: Comparison
    gate: GateSpec
    judge_blocking: dict[str, bool] = Field(default_factory=dict)
    manifests: dict[str, RunManifest]
    # Set when the job ended without running anything: the verdict is pass, for this reason.
    shortcut: str | None = None
    # Reasons the verdict carries beyond the gate's own, such as why no comparison was made.
    extra_reasons: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _known_version_and_sides(self) -> ComparisonFile:
        check_schema_version(self.schema_version, "comparison file")
        missing = {"base", "head"} - set(self.manifests)
        if missing:
            raise ValueError(f"manifests needs keys base and head; missing {sorted(missing)}")
        return self


def _field_summary(err: ValidationError) -> str:
    """Field locations and messages only, never the offending values."""
    parts = []
    for item in err.errors()[:5]:
        loc = ".".join(str(p) for p in item["loc"]) or "file"
        parts.append(f"{loc}: {item['msg']}")
    return "; ".join(parts)


def _version_problem(text: str, what: str) -> str | None:
    """The schema-version refusal when the file names another version, else None."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None
    found = data.get("schema_version") if isinstance(data, dict) else None
    if what == "run file" and isinstance(data, dict) and isinstance(data.get("manifest"), dict):
        found = data["manifest"].get("schema_version")
    if isinstance(found, int) and not isinstance(found, bool):
        try:
            check_schema_version(found, what)
        except UnsupportedSchemaVersion as exc:
            return str(exc)
    return None


def read_model(path: Path, model: type[M], what: str) -> M:
    """Read and validate a JSON file, or raise ``CliError`` naming it."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise CliError(f"{path}: {what} not found") from None
    except UnicodeDecodeError:
        raise CliError(f"{path}: {what} is not UTF-8 text") from None
    except OSError as exc:
        raise CliError(f"{path}: cannot read the {what} ({type(exc).__name__})") from None
    version = _version_problem(text, what)
    if version is not None:
        raise CliError(f"{path}: {version}")
    try:
        return model.model_validate_json(text)
    except ValidationError as err:
        raise CliError(f"{path}: invalid {what}: {_field_summary(err)}") from None


def read_run(path: Path) -> RunResult:
    return read_model(path, RunResult, "run file")


def read_comparison(path: Path) -> ComparisonFile:
    return read_model(path, ComparisonFile, "comparison file")


def _is_link(path: Path) -> bool:
    """A symlink, or on Windows a directory junction, which redirects writes the same way."""
    try:
        info = path.lstat()
    except OSError:
        return False  # nothing there yet: it will be created as a plain directory
    if stat.S_ISLNK(info.st_mode):
        return True
    # A junction is a mount-point reparse point (Path.is_junction needs Python 3.12).
    tag = getattr(info, "st_reparse_tag", 0)
    return bool(tag) and tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1)


def refuse_symlinked_dir(directory: Path) -> None:
    """Raise ``CliError`` when ``directory`` or a parent inside the working directory is a link.

    A pull request can commit a symlink at ``.kasauti`` or ``.kasauti/out``; writing
    reports through it would overwrite files anywhere the job can write.
    """
    cwd = Path(os.path.abspath(Path.cwd()))
    # abspath folds ``..`` without following links, so every link on the way is seen.
    path = Path(os.path.abspath(directory))
    chain = [path, *path.parents]
    for candidate in chain:
        inside = candidate != cwd and candidate.is_relative_to(cwd)
        if (candidate == path or inside) and _is_link(candidate):
            raise CliError(f"{directory}: refusing to write through a symlink ({candidate})")


def write_text(path: Path, text: str) -> None:
    """Write UTF-8 with LF line endings, replacing the file atomically."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
        try:
            with temp.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    except OSError as exc:
        raise CliError(f"{path}: cannot write the file ({type(exc).__name__})") from None


def write_model(path: Path, value: BaseModel) -> None:
    write_text(path, value.model_dump_json(indent=2) + "\n")
