"""Compute Kasauti's machine-readable public surface and compare it with the lock file.

Usage::

    uv run python scripts/public_api.py --check  # exit 1 when the surface changed
    uv run python scripts/public_api.py --write  # regenerate docs/public-api.lock.json

The surface is: every contract model's field names, types and whether each is
required; every protocol's members and signatures; the public constants and type
aliases in ``kasauti.models``; the ``kasauti.otel`` names; the signature of every
documented public function (``FUNCTIONS``); every command of the command line with
its option names, defaults and whether each is required; and ``kasauti.__version__``.
A change to the surface must come with a higher ``kasauti.__version__``.

Annotations are read as written in the source (every module uses postponed
annotations) and normalised, so the lock is the same on Python 3.11, 3.12 and 3.13.
"""

from __future__ import annotations

import argparse
import importlib
import inspect
import json
import re
import sys
import types
import typing
from pathlib import Path, PurePath
from typing import Any

import typer.main

import kasauti
from kasauti import cli, models, otel, protocols

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "docs" / "public-api.lock.json"
REGENERATE = "`uv run python scripts/public_api.py --write`"

CONSTANTS = ("SCHEMA_VERSION", "COST_METRIC", "LATENCY_METRIC", "LOWER_IS_BETTER")
CONSTANTS_EXIT = ("EXIT_OK", "EXIT_FAIL", "EXIT_ERROR")
ALIASES = ("Tier", "Split", "Status", "MetricKind", "TargetType", "TraceKind")
OTEL_NAMES = ("OTEL_GENAI_SEMCONV_VERSION", "OTEL_GENAI_SCHEMA_URL", "to_otel")
# The documented public functions ("Exported names" in docs/public-api.md), as module:name.
FUNCTIONS = (
    "kasauti.config:load_config",
    "kasauti.config:check_config",
    "kasauti.loader:load_cases",
    "kasauti.loader:cases_hash",
    "kasauti.loader:fingerprint",
    "kasauti.targets.factory:make_target",
    "kasauti.targets.factory:open_target",
    "kasauti.runner:run_suite",
    "kasauti.cache:cache_key",
    "kasauti.checks.registry:build_check",
    "kasauti.checks.scoring:score_outputs",
    "kasauti.checks.text:normalize_text",
    "kasauti.checks.items:assign",
    "kasauti.checks.confidence:calibration_error",
    "kasauti.checks.confidence:debiased_calibration_error",
    "kasauti.judge.rubric:load_rubric",
    "kasauti.judge.rubric:rubric_hash",
    "kasauti.judge.labels:load_labels",
    "kasauti.judge.calibration:calibrate",
    "kasauti.judge.calibration:corrected",
    "kasauti.judge.calibration:judge_can_block",
    "kasauti.judge.calibration:youden_interval",
    "kasauti.judge.calibration:describe",
    "kasauti.judge.calibration:load_calibration",
    "kasauti.judge.calibration:save_calibration",
    "kasauti.stats.intervals:wilson",
    "kasauti.stats.paired:paired_binary",
    "kasauti.stats.paired:paired_graded",
    "kasauti.stats.power:detectable_drop",
    "kasauti.stats.reliability:pass_k",
    "kasauti.stats.multiple:holm_reject",
    "kasauti.compare:compare",
    "kasauti.gate:decide",
    "kasauti.report.markdown:render_markdown",
    "kasauti.report.json_report:render_json",
    "kasauti.github:upsert_comment",
    "kasauti.github:write_step_summary",
    "kasauti.perturb.generate:generate",
    "kasauti.perturb.invariance:score_invariance",
    "kasauti.pipeline:run_once",
    "kasauti.pipeline:run_ci",
    "kasauti.audit.runner:audit",
    "kasauti.packs.registry:load_packs",
    "kasauti.packs.registry:get_pack",
    "kasauti.models:check_schema_version",
    "kasauti.models:check_target_url",
)
_MODULE_PREFIX = re.compile(
    r"\b(?:typing|typing_extensions|collections\.abc|kasauti\.models|datetime|pathlib)\."
)
_OPTIONAL = re.compile(r"\bOptional\[([^\[\]]+)\]")
_UNSET_TYPES = frozenset({"Sentinel", "_Unset", "UnsetType"})


def type_name(annotation: Any) -> str:
    """A stable, readable name for a type annotation."""
    if isinstance(annotation, type) and not isinstance(annotation, types.GenericAlias):
        return annotation.__name__
    return _MODULE_PREFIX.sub("", str(annotation))


def _model_classes() -> list[type[models.Model]]:
    found = [
        obj
        for obj in vars(models).values()
        if isinstance(obj, type) and issubclass(obj, models.Model) and obj is not models.Model
    ]
    return sorted(found, key=lambda cls: cls.__name__)


def _models_surface() -> dict[str, Any]:
    return {
        cls.__name__: {
            "fields": {
                name: {"required": info.is_required(), "type": type_name(info.annotation)}
                for name, info in cls.model_fields.items()
            }
        }
        for cls in _model_classes()
    }


def _protocol_members(proto: type) -> dict[str, str]:
    members: dict[str, str] = {}
    for name, hint in inspect.get_annotations(proto).items():
        members[name] = f"attribute: {hint}"
    for name, value in proto.__dict__.items():
        if name.startswith("_") or not callable(value):
            continue
        prefix = "async def" if inspect.iscoroutinefunction(value) else "def"
        members[name] = f"{prefix} {name}{inspect.signature(value)}"
    return members


def _protocols_surface() -> dict[str, Any]:
    found = {
        name: obj
        for name, obj in vars(protocols).items()
        if isinstance(obj, type)
        and getattr(obj, "_is_protocol", False)
        and obj.__module__ == protocols.__name__
    }
    return {name: _protocol_members(found[name]) for name in sorted(found)}


def _constants_surface() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in (*CONSTANTS, *CONSTANTS_EXIT):
        value = getattr(models, name)
        out[name] = sorted(value) if isinstance(value, frozenset) else value
    for name in ALIASES:
        out[name] = sorted(typing.get_args(getattr(models, name)))
    return out


def _otel_surface() -> dict[str, str]:
    out: dict[str, str] = {}
    for name in OTEL_NAMES:
        value = getattr(otel, name)
        out[name] = f"def {name}{inspect.signature(value)}" if callable(value) else str(value)
    return out


def _default_text(value: Any) -> str | None:
    """A default value as text that is the same on every OS and Python version."""
    if value is inspect.Parameter.empty:
        return None
    if type(value).__name__ in _UNSET_TYPES:  # click 8.2+ marks an unset default this way
        return repr(None)
    if isinstance(value, PurePath):
        return repr(value.as_posix())
    if isinstance(value, set | frozenset):  # set order follows the hash seed
        return repr(sorted(value, key=repr))
    if inspect.isfunction(value) or inspect.isbuiltin(value) or inspect.isclass(value):
        return f"{value.__module__}.{value.__qualname__}"
    text = repr(value)
    if " at 0x" in text:
        raise ValueError(f"default {text} has no stable text; give its type a __repr__")
    return text


def annotation_text(annotation: Any) -> str | None:
    """An annotation as normalised text: no module prefixes, ``X | None`` unions, one spacing."""
    if annotation is inspect.Parameter.empty:
        return None
    text = annotation if isinstance(annotation, str) else type_name(annotation)
    text = _MODULE_PREFIX.sub("", text)
    text = _OPTIONAL.sub(r"\1 | None", text)
    return " ".join(text.replace(" ,", ",").split())


def signature_of(func: Any) -> dict[str, Any]:
    """Parameters (kind, annotation, default) and return annotation of one function."""
    sig = inspect.signature(func, eval_str=False)
    written = [p.annotation for p in sig.parameters.values()] + [sig.return_annotation]
    evaluated = [a for a in written if a is not inspect.Parameter.empty and not isinstance(a, str)]
    if evaluated:
        # str() of a typing object differs between Python versions: the lock would drift.
        raise ValueError(f"{func.__module__}.{func.__qualname__}: use postponed annotations")
    return {
        "async": inspect.iscoroutinefunction(func),
        "parameters": [
            {
                "name": p.name,
                "kind": p.kind.name,
                "annotation": annotation_text(p.annotation),
                "default": _default_text(p.default),
            }
            for p in sig.parameters.values()
        ],
        "returns": annotation_text(sig.return_annotation),
    }


def _functions_surface() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for dotted in FUNCTIONS:
        module, _, name = dotted.partition(":")
        out[f"{module}.{name}"] = signature_of(getattr(importlib.import_module(module), name))
    return out


def _cli_params(command: Any) -> dict[str, Any]:
    return {
        "/".join([*param.opts, *param.secondary_opts]): {
            "default": None if param.required else _default_text(param.default),
            "required": bool(param.required),
        }
        for param in command.params
    }


def cli_surface() -> dict[str, Any]:
    """Every command and its options, read from the Typer app in ``kasauti.cli``."""
    out: dict[str, Any] = {}
    stack: list[tuple[str, Any]] = [("kasauti", typer.main.get_command(cli.app))]
    while stack:
        path, command = stack.pop()
        out[path] = _cli_params(command)
        subcommands = getattr(command, "commands", {})
        stack += [(f"{path} {name}", sub) for name, sub in subcommands.items()]
    return dict(sorted(out.items()))


def compute_surface() -> dict[str, Any]:
    """The public surface of the installed ``kasauti``, as plain JSON data."""
    return {
        "cli": cli_surface(),
        "constants": _constants_surface(),
        "functions": _functions_surface(),
        "models": _models_surface(),
        "otel": _otel_surface(),
        "protocols": _protocols_surface(),
    }


def render_lock(surface: dict[str, Any], version: str) -> str:
    """The exact text of the lock file."""
    data = {"kasauti_version": version, "surface": surface}
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?")
_PHASE = {"a": 0, "b": 1, "rc": 2, None: 3}


def version_key(version: str) -> tuple[int, ...]:
    """Order ``X.Y.Z`` and ``X.Y.Z{a,b,rc}N`` versions; a final release sorts last."""
    match = _VERSION.fullmatch(version.strip())
    if match is None:
        raise ValueError(f"unsupported version {version!r}; use X.Y.Z or X.Y.Z(a|b|rc)N")
    major, minor, patch, phase, number = match.groups()
    return (int(major), int(minor), int(patch), _PHASE[phase], int(number or 0))


def diff_paths(old: Any, new: Any, prefix: str = "") -> list[str]:
    """Dotted paths whose value was added, removed or changed between two surfaces."""
    if not (isinstance(old, dict) and isinstance(new, dict)):
        return [] if old == new else [prefix or "<root>"]
    paths: list[str] = []
    for key in sorted(set(old) | set(new)):
        path = f"{prefix}.{key}" if prefix else str(key)
        if key not in old or key not in new:
            paths.append(path)
        else:
            paths.extend(diff_paths(old[key], new[key], path))
    return paths


def _short(path: str) -> str:
    """``models.Case.fields.weight`` reads better as ``Case.weight``."""
    return path.replace(".fields.", ".").removeprefix("models.").removeprefix("protocols.")


def check_lock(lock: dict[str, Any], surface: dict[str, Any], version: str) -> list[str]:
    """Problems with the lock file, as messages for the developer. Empty means clean."""
    locked_version = str(lock.get("kasauti_version", ""))
    changed = diff_paths(lock.get("surface", {}), surface)
    if changed:
        names = ", ".join(_short(p) for p in changed)
        if not locked_version or version_key(version) <= version_key(locked_version):
            return [
                f"The public surface changed ({names}) but kasauti.__version__ is still "
                f"{version} (lock: {locked_version}). Please bump kasauti.__version__ (and the "
                f"version in pyproject.toml), then regenerate the lock with {REGENERATE}."
            ]
        return [
            f"The public surface changed ({names}) and the version is now {version}; "
            f"regenerate docs/public-api.lock.json with {REGENERATE} and commit it."
        ]
    if locked_version != version:
        return [
            f"kasauti.__version__ is {version} but the lock records {locked_version}; "
            f"regenerate docs/public-api.lock.json with {REGENERATE}."
        ]
    return []


def _read_lock(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8") as fh:
        data: dict[str, Any] = json.load(fh)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check or write the public-API lock file.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    parser.add_argument("--lock", type=Path, default=LOCK_PATH)
    args = parser.parse_args(argv)
    lock_path: Path = args.lock
    surface = compute_surface()
    if args.write:
        lock_path.write_text(
            render_lock(surface, kasauti.__version__), encoding="utf-8", newline="\n"
        )
        return 0
    problems = check_lock(_read_lock(lock_path), surface, kasauti.__version__)
    for problem in problems:
        sys.stderr.write(problem + "\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
