"""Load and check ``kasauti.yaml``.

Every error names the file and the YAML line of the offending key. The YAML is
composed into nodes first (no tags are constructed), so a pydantic error
location can be walked back to a line.
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Collection, Sequence
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from kasauti.loader import UnsafeGlobError, expand_globs
from kasauti.models import (
    INVARIANCE_METRIC,
    LOWER_IS_BETTER,
    Case,
    KasautiConfig,
    SuiteConfig,
)
from kasauti.protocols import Check

logger = logging.getLogger("kasauti.config")

Loc = Sequence[str | int]


class ConfigError(ValueError):
    """``kasauti.yaml`` is missing or invalid. Each line names ``file:line``."""


def _step(node: yaml.Node, step: str | int) -> tuple[yaml.Node, yaml.Node] | None:
    """``(node to report, child)`` for one location step, or None when absent."""
    if isinstance(node, yaml.MappingNode):
        for key, value in node.value:
            if isinstance(key, yaml.ScalarNode) and key.value == str(step):
                return key, value
        return None
    is_index = isinstance(node, yaml.SequenceNode) and isinstance(step, int)
    if is_index and 0 <= int(step) < len(node.value):
        child: yaml.Node = node.value[int(step)]
        return child, child
    return None


def _line_of(node: yaml.Node, loc: Loc) -> int:
    """1-based line of the deepest key in ``loc`` that exists in the YAML tree."""
    line = node.start_mark.line + 1
    for step in loc:
        found = _step(node, step)
        if found is None:
            break
        line = found[0].start_mark.line + 1
        node = found[1]
    return line


def duplicate_keys(node: yaml.Node) -> list[tuple[str, int, int]]:
    """``(key, first line, repeated line)`` for every repeated mapping key, at any depth.

    YAML loaders keep the last value of a repeated key and say nothing, so a pasted
    fragment can silently replace a whole block. Lines are 1-based. Inner mappings
    are reported before the mapping that holds them.
    """
    found: list[tuple[str, int, int]] = []
    seen: set[int] = set()  # an alias reuses its anchor's node, and may point back at it
    stack: list[tuple[yaml.Node, bool]] = [(node, False)]
    while stack:
        current, expanded = stack.pop()
        if isinstance(current, yaml.MappingNode) and expanded:
            found += _repeats_in(current)
            continue
        if id(current) in seen:
            continue
        seen.add(id(current))
        if isinstance(current, yaml.MappingNode):
            stack.append((current, True))
            for key, value in reversed(current.value):
                stack += [(value, False), (key, False)]
        elif isinstance(current, yaml.SequenceNode):
            stack += [(item, False) for item in reversed(current.value)]
    return found


_MERGE_TAG = "tag:yaml.org,2002:merge"


def _repeats_in(mapping: yaml.MappingNode) -> list[tuple[str, int, int]]:
    """Repeated scalar keys of one mapping. Keys match by resolved tag and text."""
    first: dict[tuple[str, str], int] = {}
    repeats: list[tuple[str, int, int]] = []
    for key, _ in mapping.value:
        if not isinstance(key, yaml.ScalarNode) or key.tag == _MERGE_TAG:
            continue
        line = key.start_mark.line + 1
        ident = (key.tag, key.value)
        if ident in first:
            repeats.append((key.value, first[ident], line))
        else:
            first[ident] = line
    return repeats


def duplicate_key_lines(path: Path, node: yaml.Node) -> list[str]:
    """One ``file:line: duplicate key`` message per repeated key, naming both lines."""
    return [
        f"{path}:{again}: duplicate key {key!r} (first at {path}:{first}); "
        "merge the two blocks into one"
        for key, first, again in duplicate_keys(node)
    ]


def _compose(path: Path, text: str) -> tuple[yaml.Node, Any]:
    try:
        node = yaml.compose(text, Loader=yaml.SafeLoader)
        if node is not None:
            repeated = duplicate_key_lines(path, node)
            if repeated:
                raise ConfigError("\n".join(repeated))
        data = yaml.safe_load(text)
    except yaml.MarkedYAMLError as err:
        mark = err.problem_mark or err.context_mark
        line = mark.line + 1 if mark is not None else 1
        problem = err.problem or err.context or "cannot parse"
        raise ConfigError(f"{path}:{line}: invalid YAML: {problem}") from None
    except yaml.YAMLError as err:
        raise ConfigError(f"{path}: invalid YAML: {type(err).__name__}") from None
    if node is None or not isinstance(node, yaml.MappingNode) or not isinstance(data, dict):
        raise ConfigError(f"{path}:1: the top level must be a mapping with a 'suites' key")
    return node, data


def _format_errors(path: Path, node: yaml.Node, err: ValidationError) -> str:
    lines = []
    for item in err.errors():
        loc = item["loc"]
        where = ".".join(str(p) for p in loc) or "config"
        msg = item["msg"].removeprefix("Value error, ")
        lines.append(f"{path}:{_line_of(node, loc)}: {where}: {msg}")
    return "\n".join(lines)


def _unknown_check_message(name: str, known: Collection[str]) -> str:
    close = difflib.get_close_matches(name, list(known), n=1)
    if close:
        return f"unknown check {name!r}; did you mean {close[0]!r}?"
    return f"unknown check {name!r}; known checks: {', '.join(sorted(known))}"


def _unknown_in_suite(suite: SuiteConfig, known: Collection[str]) -> list[tuple[int, str]]:
    """``(check index, message)`` for each check name not in ``known``."""
    return [
        (j, _unknown_check_message(spec.check, known))
        for j, spec in enumerate(suite.checks)
        if spec.check not in known
    ]


def _unknown_checks(config: KasautiConfig, known: Collection[str]) -> list[tuple[Loc, str]]:
    return [
        (("suites", i, "checks", j, "check"), msg)
        for i, suite in enumerate(config.suites)
        for j, msg in _unknown_in_suite(suite, known)
    ]


def _read_config_text(path: Path) -> str:
    """The config text (a UTF-8 BOM is dropped). Every read failure is a ``ConfigError``."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ConfigError(f"{path}: config file not found") from None
    except IsADirectoryError:
        raise ConfigError(f"{path}: is a directory, not a config file") from None
    except UnicodeDecodeError as err:
        raise ConfigError(
            f"{path}: not valid UTF-8 (byte {err.start}); save the file as UTF-8"
        ) from None
    except OSError as err:
        # Windows reports a directory as PermissionError, not IsADirectoryError.
        if path.is_dir():
            raise ConfigError(f"{path}: is a directory, not a config file") from None
        reason = err.strerror or type(err).__name__
        raise ConfigError(f"{path}: cannot read config file: {reason}") from None


def load_config(path: Path, *, known_checks: Collection[str] | None = None) -> KasautiConfig:
    """Parse and validate ``kasauti.yaml``. Raises ``ConfigError`` naming file and line."""
    text = _read_config_text(path)
    node, data = _compose(path, text)
    try:
        config = KasautiConfig.model_validate(data)
    except ValidationError as err:
        raise ConfigError(_format_errors(path, node, err)) from err
    if known_checks is not None:
        unknown = _unknown_checks(config, known_checks)
        if unknown:
            raise ConfigError(
                "\n".join(f"{path}:{_line_of(node, loc)}: {msg}" for loc, msg in unknown)
            )
    logger.debug("loaded %d suite(s) from %s", len(config.suites), path)
    return config


def _gate_problems(suite: SuiteConfig) -> list[str]:
    produced = {spec.metric_name for spec in suite.checks} | LOWER_IS_BETTER
    if suite.invariance is not None:
        produced.add(INVARIANCE_METRIC)
    problems: list[str] = []
    for metric, rule in suite.gate.metrics.items():
        if metric == INVARIANCE_METRIC and metric not in produced:
            problems.append(
                f"gated metric {metric!r} needs an 'invariance' block; the suite has "
                "no 'invariance' block"
            )
        elif metric not in produced:
            problems.append(f"gated metric {metric!r} is produced by no check")
        if metric in LOWER_IS_BETTER:
            wrong = [k for k in ("min", "max_drop") if getattr(rule, k) is not None]
            fix = "use max / max_rise"
        else:
            wrong = [k for k in ("max", "max_rise") if getattr(rule, k) is not None]
            fix = "use min / max_drop"
        if wrong:
            direction = "lower" if metric in LOWER_IS_BETTER else "higher"
            problems.append(
                f"metric {metric!r} is {direction}-is-better but sets {' and '.join(wrong)}; {fix}"
            )
    return problems


_RELIABILITY_KEYS = ("min_pass_k", "min_consistency")


def _reliability_problems(suite: SuiteConfig) -> list[str]:
    """``min_pass_k`` and ``min_consistency`` need trials above 1, a share, and a checked metric."""
    problems: list[str] = []
    for metric, rule in suite.gate.metrics.items():
        for key in _RELIABILITY_KEYS:
            value: float | None = getattr(rule, key)
            if value is None:
                continue
            if suite.trials == 1:
                problems.append(
                    f"metric {metric!r} sets {key} but the suite runs one trial; "
                    "set trials to 2 or more, or remove it"
                )
            if not 0.0 <= value <= 1.0:
                problems.append(f"metric {metric!r}: {key} must be between 0 and 1")
            if metric in LOWER_IS_BETTER:
                problems.append(
                    f"metric {metric!r} sets {key}, but {metric} is measured, not passed "
                    "or failed; set it on a check's metric"
                )
    return problems


def _fingerprint_problems(suite: SuiteConfig, root: Path) -> list[str]:
    problems: list[str] = []
    for pattern in suite.fingerprint:
        try:
            matches = expand_globs([pattern], root)
        except UnsafeGlobError as err:
            problems.append(str(err))
            continue
        if not matches[pattern]:
            problems.append(f"fingerprint glob {pattern!r} matches no file")
    return problems


_SECRET_WORDS = frozenset(
    {"KEY", "KEYS", "TOKEN", "SECRET", "SECRETS", "PASSWORD", "PASSWORDS", "PASSWD", "PWD"}
    | {"CREDENTIAL", "CREDENTIALS"}
)
_SECRET_SUFFIXES = ("KEY", "TOKEN", "SECRET", "PASSWORD")


def _looks_like_a_secret(name: str) -> bool:
    """True for names such as API_KEY or GITHUB_TOKEN; false for MAX_OUTPUT_TOKENS.

    The name is read word by word, so a setting that merely counts tokens is not
    mistaken for a credential.
    """
    upper = name.upper()
    words = [word for word in re.split(r"[^A-Z0-9]+", upper) if word]
    return any(word in _SECRET_WORDS for word in words) or upper.endswith(_SECRET_SUFFIXES)


def _fingerprint_env_problems(suite: SuiteConfig) -> list[str]:
    return [
        f"fingerprint_env {name!r} looks like a secret; its value would enter the "
        "fingerprint, so list only non-secret settings"
        for name in suite.fingerprint_env
        if _looks_like_a_secret(name)
    ]


def _invariance_problems(suite: SuiteConfig, root: Path) -> list[str]:
    spec = suite.invariance
    if spec is None:
        return []
    problems: list[str] = []
    if not (root / spec.cases).is_file():
        problems.append(f"invariance cases file {spec.cases!r} not found")
    if not spec.fields:
        problems.append("invariance.fields is empty: name at least one output path")
    return problems


def _yaml_duplicate_problems(path: Path) -> list[str]:
    """Repeated keys in a YAML file another module loads. Unreadable files are theirs to report."""
    try:
        node = yaml.compose(path.read_text(encoding="utf-8-sig"), Loader=yaml.SafeLoader)
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return []
    return [] if node is None else duplicate_key_lines(path, node)


def _rubric_problems(suite: SuiteConfig, root: Path) -> list[str]:
    paths = {
        root / rubric
        for spec in suite.checks
        if spec.check == "judge" and isinstance(rubric := spec.params.get("rubric"), str)
    }
    inside = [p for p in sorted(paths) if p.resolve().is_relative_to(root.resolve())]
    return [line for path in inside if path.is_file() for line in _yaml_duplicate_problems(path)]


def unchecked_safety_cases(cases: list[Case], checks: list[Check]) -> list[str]:
    """Ids of safety-tier cases to which no check applies, in case order."""
    return [
        case.id
        for case in cases
        if case.tier == "safety" and not any(check.applies(case) for check in checks)
    ]


def check_config(
    config: KasautiConfig, root: Path, *, known_checks: Collection[str] | None = None
) -> list[str]:
    """Semantic problems a valid config can still have, one readable line each.

    ``root`` is the directory holding ``kasauti.yaml``: relative paths resolve
    against it.
    """
    problems: list[str] = []
    for suite in config.suites:
        found: list[str] = []
        if not (root / suite.cases).is_file():
            found.append(f"cases file {suite.cases!r} not found")
        if known_checks is not None:
            found += [msg for _, msg in _unknown_in_suite(suite, known_checks)]
        found += _gate_problems(suite)
        found += _reliability_problems(suite)
        found += _fingerprint_problems(suite, root)
        found += _fingerprint_env_problems(suite)
        found += _invariance_problems(suite, root)
        found += _rubric_problems(suite, root)
        problems += [f"suite {suite.name!r}: {p}" for p in found]
    return problems
