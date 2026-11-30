"""The ``custom`` check: a user function named ``module:function``.

The function is called as ``function(case, out)``, sync or async, and returns a
``CheckResult`` (its check and metric are replaced), a ``bool`` (1 or 0) or a
number (the score, passing at ``pass_threshold``, default 1.0).

With a project ``root`` the module is loaded from that directory by file path,
under a private name derived from the file's location, so ``sys.path`` is
neither used nor changed and two projects with a module of the same name never
share it. Such a module's own top-level imports still resolve through
``sys.path``; keep a custom check in one file or a package with absolute imports
of installed code. The module runs in the Kasauti process with its full
environment (see "Trust model" in AGENTS.md).
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import re
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from kasauti.checks.base import BaseCheck
from kasauti.models import Case, CaseOutput, CheckResult, CheckSpec
from kasauti.util import sha256_hex

_MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
_PRIVATE_PREFIX = "_kasauti_custom_"


def _split_ref(ref: str) -> tuple[str, str]:
    module_name, sep, attr = ref.partition(":")
    if not sep or not _MODULE_NAME.fullmatch(module_name) or not attr.isidentifier():
        raise ValueError(f"custom: 'function' must look like module:function, got {ref!r}")
    return module_name, attr


def _module_file(root: Path, module_name: str) -> Path:
    """The file for ``a.b`` under ``root``: ``a/b.py`` or ``a/b/__init__.py``."""
    base = root.resolve().joinpath(*module_name.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    raise ValueError(f"custom: cannot find module {module_name!r} under the project root")


def _exec_file(path: Path, module_name: str) -> ModuleType:
    private = _PRIVATE_PREFIX + sha256_hex(str(path))[:16]
    loaded = sys.modules.get(private)
    if loaded is not None:
        # Two checks naming one file share one module, as a normal import would.
        return loaded
    spec = importlib.util.spec_from_file_location(private, path)
    if spec is None or spec.loader is None:
        raise ImportError(module_name)
    module = importlib.util.module_from_spec(spec)
    # Registered under its private name only, so dataclasses and pickling inside it work.
    sys.modules[private] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(private, None)
        raise
    return module


def _import(module_name: str, root: Path | None) -> ModuleType:
    path = _module_file(root, module_name) if root is not None else None
    try:
        if path is not None:
            return _exec_file(path, module_name)
        return importlib.import_module(module_name)
    except (Exception, SystemExit) as exc:
        # Importing runs user code; its message may quote secrets, so only the type is kept.
        raise ValueError(
            f"custom: cannot import module {module_name!r}: {type(exc).__name__}"
        ) from None


def load_function(ref: str, root: Path | None = None) -> Callable[..., Any]:
    """Load ``module:function``, from ``root`` by path when given.

    ``ValueError`` when the reference is malformed or the function cannot be
    found, imported or called.
    """
    module_name, attr = _split_ref(ref)
    module = _import(module_name, root)
    function: object = getattr(module, attr, None)
    if not callable(function):
        raise ValueError(f"custom: {ref!r} is not a callable")
    return function


class Custom(BaseCheck):
    """Delegates scoring to a user function."""

    name = "custom"
    required_params = frozenset({"function"})
    optional_params = frozenset({"pass_threshold"})

    def __init__(self, spec: CheckSpec, *, root: Path | None = None) -> None:
        super().__init__(spec, root=root)
        self.function = load_function(self.param_str("function"), root)
        threshold = self.params.get("pass_threshold", 1.0)
        if not isinstance(threshold, int | float) or isinstance(threshold, bool):
            raise ValueError("custom: 'pass_threshold' must be a number")
        self.pass_threshold = float(threshold)

    async def _score(self, case: Case, out: CaseOutput) -> CheckResult:
        value = self.function(case, out)
        if inspect.isawaitable(value):
            value = await value
        if isinstance(value, CheckResult):
            return value.model_copy(update={"check": self.name, "metric": self.metric})
        if isinstance(value, bool):
            return self.result(1.0 if value else 0.0)
        if isinstance(value, int | float):
            score = float(value)
            return self.result(score, passed=score >= self.pass_threshold)
        return self.error(f"function returned {type(value).__name__}, not a score")
