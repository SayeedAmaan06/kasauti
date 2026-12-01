"""The ``python`` target: call ``module:function(input)``, sync or async.

The function is imported on first call, so a bad spec becomes
``CaseOutput.error``. Its module is loaded from the target's own ``cwd``: when a
module of that name was already loaded from another target root (base and head
checkouts in one process), it and its submodules are evicted and imported again,
so each root runs its own code. A module named like a file or package directly
under the root but loaded from anywhere else is set aside the same way, so it
cannot stand in for the target's own sibling. Everything the import changed (the root on
``sys.path``, modules evicted and added) is undone in ``aclose``, or at once
when the import fails.

A sync function runs on daemon threads owned by the target and bounded by its
concurrency (``DaemonPool``), shut down in ``aclose``. On timeout the call
returns an error, but Python cannot stop the thread, so it may run on in the
background and hold one of the target's own workers; it never starves the event
loop's default pool and, being a daemon thread, never delays interpreter exit.
A timeout or a raised exception is retried up to ``TargetSpec.retries`` times;
a retried sync timeout can overlap the abandoned first run, so a function with
side effects may run twice.
The function runs in-process with the full environment: use a ``command``
target for isolation.
"""

from __future__ import annotations

import asyncio
import copy
import importlib
import inspect
import logging
import sys
import threading
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets.daemonpool import DaemonPool, RaisedBaseException
from kasauti.targets.envelope import build_output, elapsed_ms, error_output, now
from kasauti.targets.retry import Attempt, Sleep, with_retries

log = logging.getLogger("kasauti.targets.python")
_IMPORT_LOCK = threading.Lock()
# Every root a python target has imported from, so only modules loaded from one
# of them (never the standard library or site-packages) are ever evicted.
_TARGET_ROOTS: set[Path] = set()
# Open targets holding each root on ``sys.path``, and the root's index there before
# the first of them (``None``: it was absent). Guarded by ``_IMPORT_LOCK``.
_PATH_HOLDS: dict[str, int] = {}
_PATH_ORIGIN: dict[str, int | None] = {}
# Modules added by a target that has since closed: never put back into sys.modules.
_RELEASED: weakref.WeakSet[ModuleType] = weakref.WeakSet()
THREAD_NAME_PREFIX = "kasauti-python-target"
# Never evicted, even under a target root: the interpreter's own environment
# (a project .venv included) and Kasauti itself.
_KASAUTI_DIR = Path(__file__).resolve().parents[1]
_PROTECTED: tuple[Path, ...] = tuple(
    {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve(), Path(__file__).parents[1]}
)


class LoadError(ValueError):
    """The ``module:function`` spec does not name a callable."""


def _module_location(module: ModuleType) -> Path | None:
    location = getattr(module, "__file__", None)
    if not location:
        # A namespace package has no file; its first search path stands in.
        paths = list(getattr(module, "__path__", None) or [])
        location = paths[0] if paths else None
    if not isinstance(location, str):
        return None
    try:
        return Path(location).resolve()
    except (OSError, ValueError):
        return None


def _module_root(module: ModuleType) -> Path | None:
    """The innermost target root ``module`` was loaded from, if any."""
    path = _module_location(module)
    if path is None or any(path.is_relative_to(p) for p in _PROTECTED):
        return None
    owners = [root for root in _TARGET_ROOTS if path.is_relative_to(root)]
    return max(owners, key=lambda root: len(root.parts), default=None)


def _evict_foreign(root: Path) -> dict[str, ModuleType]:
    """Drop every module loaded from another target root, so ``root`` imports its own.

    This covers the target's package and any sibling helper it imports. A
    function that imports lazily at call time still resolves against whichever
    root is first on ``sys.path`` then; run base and head in separate processes
    for full isolation. Returns what was dropped, so it can be put back.
    """
    foreign = {
        name: module
        for name, module in list(sys.modules.items())
        if isinstance(module, ModuleType) and _module_root(module) not in (None, root)
    }
    for name in foreign:
        del sys.modules[name]
    if foreign:
        log.debug("re-importing %d modules that another target root had loaded", len(foreign))
    return foreign


def _root_module_names(root: Path) -> frozenset[str]:
    """Names importable straight from ``root``: ``<name>.py`` and ``<name>/__init__.py``."""
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        log.warning("could not list python target root: %s", type(exc).__name__)
        return frozenset()
    names = {e.stem for e in entries if e.suffix == ".py" and e.is_file()}
    names |= {e.name for e in entries if e.is_dir() and (e / "__init__.py").is_file()}
    return frozenset(names - {"__main__"})


def _belongs_to_interpreter(name: str, location: Path) -> bool:
    """True for a standard-library module or one installed in this environment."""
    if name.partition(".")[0] in sys.stdlib_module_names:
        return True
    prefixes = {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()}
    return any(location.is_relative_to(prefix) for prefix in prefixes)


def _evict_shadowed(root: Path) -> dict[str, ModuleType]:
    """Set aside modules (and their submodules) named like a module directly under
    ``root`` but loaded from elsewhere, so the target imports its own file.

    Built-in modules with no file, Kasauti's own modules, the standard library and
    installed packages are left alone: swapping one of those under a running
    interpreter breaks code that has nothing to do with the target.
    """
    names = _root_module_names(root)
    shadowed: dict[str, ModuleType] = {}
    for name, module in list(sys.modules.items()):
        if name.partition(".")[0] not in names or not isinstance(module, ModuleType):
            continue
        location = _module_location(module)
        if location is None or location.is_relative_to(root):
            continue
        if location.is_relative_to(_KASAUTI_DIR) or _belongs_to_interpreter(name, location):
            continue  # never pull Kasauti, the standard library or an installed package away
        shadowed[name] = module
    for name in shadowed:
        del sys.modules[name]
    if shadowed:
        log.debug("setting aside %d same-named modules loaded from outside the root", len(shadowed))
    return shadowed


@dataclass(frozen=True)
class ImportChanges:
    """What one target's import changed in the interpreter, undone by ``release``."""

    root: str
    added: dict[str, ModuleType]
    evicted: dict[str, ModuleType]


def _hold_path(root: str) -> None:
    """Put ``root`` first on ``sys.path``, remembering where it stood before any target."""
    if _PATH_HOLDS.get(root, 0) == 0:
        _PATH_ORIGIN[root] = sys.path.index(root) if root in sys.path else None
    if root in sys.path:
        sys.path.remove(root)
    sys.path.insert(0, root)
    _PATH_HOLDS[root] = _PATH_HOLDS.get(root, 0) + 1


def _release_path(root: str) -> None:
    """Drop one hold; the last one puts ``sys.path`` back as it was for ``root``."""
    holds = _PATH_HOLDS.get(root, 0) - 1
    if holds > 0:
        _PATH_HOLDS[root] = holds
        return
    _PATH_HOLDS.pop(root, None)
    origin = _PATH_ORIGIN.pop(root, None)
    if root in sys.path:
        sys.path.remove(root)
    if origin is not None:
        sys.path.insert(min(origin, len(sys.path)), root)


def release(changes: ImportChanges) -> None:
    """Undo ``changes``: drop modules the target added, restore those it evicted.

    A module added by a target that has closed is never put back, so closing
    base and head in either order leaves ``sys.modules`` as it was.
    """
    with _IMPORT_LOCK:
        _undo(changes)


def _undo(changes: ImportChanges) -> None:
    """``release`` for a caller already holding the lock."""
    for name, module in changes.added.items():
        if sys.modules.get(name) is module:
            del sys.modules[name]
        _RELEASED.add(module)
    for name, module in changes.evicted.items():
        if name not in sys.modules and module not in _RELEASED:
            sys.modules[name] = module
    _release_path(changes.root)


def _import_from(module_name: str, root: Path) -> tuple[ModuleType, ImportChanges]:
    """Import ``module_name`` with ``root`` first on ``sys.path``. Caller holds the lock.

    On failure everything this import changed is undone before the error propagates.
    """
    _TARGET_ROOTS.add(root)
    root_str = str(root)
    _hold_path(root_str)
    evicted = _evict_foreign(root)
    evicted |= _evict_shadowed(root)
    before = set(sys.modules)

    def changes() -> ImportChanges:
        added = {n: m for n, m in list(sys.modules.items()) if n not in before}
        return ImportChanges(root=root_str, added=added, evicted=evicted)

    importlib.invalidate_caches()
    try:
        module = importlib.import_module(module_name)
    except BaseException:
        _undo(changes())
        raise
    return module, changes()


def _load(module_name: str, attr: str, root: Path) -> tuple[Callable[..., Any], ImportChanges]:
    with _IMPORT_LOCK:
        try:
            module, changes = _import_from(module_name, root)
        except (Exception, SystemExit) as exc:
            # Any failure in user code at import time: name the type, never the message.
            message = f"could not import python target module: {type(exc).__name__}"
            raise LoadError(message) from None
        try:
            function = getattr(module, attr, None)
        except Exception:  # a module __getattr__ that raises
            function = None
        if function is None or not callable(function):
            _undo(changes)
            raise LoadError("python target attribute is missing or not callable")
    return function, changes


def load_function(spec: str, cwd: Path) -> tuple[Callable[..., Any], ImportChanges]:
    """The function and what importing it changed; pass the latter to ``release``."""
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise LoadError("python target function must look like 'module:function'")
    return _load(module_name, attr, cwd.resolve())


class PythonTarget:
    def __init__(self, spec: TargetSpec, cwd: Path, sleep: Sleep = asyncio.sleep) -> None:
        self._spec = spec
        self._cwd = cwd
        self._sleep = sleep
        self._function: Callable[..., Any] | None = None
        self._changes: ImportChanges | None = None
        self._pool = DaemonPool(spec.concurrency, THREAD_NAME_PREFIX)
        self._closed = False

    def _resolve(self) -> Callable[..., Any]:
        if self._function is None:
            self._function, self._changes = load_function(self._spec.function or "", self._cwd)
        return self._function

    async def _invoke(self, function: Callable[..., Any], case_input: dict[str, Any]) -> Any:
        if inspect.iscoroutinefunction(function):
            return await function(case_input)
        result = await self._pool.submit(function, case_input)
        if inspect.isawaitable(result):
            return await result
        return result

    async def _attempt(self, function: Callable[..., Any], case: Case) -> Attempt[Any]:
        if self._closed:
            return Attempt(error="python target is closed")
        # A fresh copy per attempt: the function may mutate its input.
        case_input = copy.deepcopy(case.input)
        timeout = self._spec.timeout_s
        try:
            raw = await asyncio.wait_for(self._invoke(function, case_input), timeout)
        except TimeoutError:
            return Attempt(error=f"python target timed out after {timeout:g}s", retryable=True)
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            # aclose cancelled the queued job, not this task: call() must not raise.
            return Attempt(error="python target is closed")
        except (Exception, SystemExit) as exc:
            raised = exc.original if isinstance(exc, RaisedBaseException) else exc
            log.debug("python target raised %s", type(raised).__name__)
            return Attempt(error=f"python target raised {type(raised).__name__}", retryable=True)
        return Attempt(value=raw)

    async def call(self, case: Case, trial: int) -> CaseOutput:
        start = now()
        if self._closed:
            return error_output(case, trial, "python target is closed")
        try:
            function = self._resolve()
        except LoadError as exc:
            return error_output(case, trial, str(exc), elapsed_ms(start))

        async def once() -> Attempt[Any]:
            return await self._attempt(function, case)

        result = await with_retries(once, self._spec.retries, self._sleep)
        if result.error is not None:
            return error_output(case, trial, result.error, elapsed_ms(start))
        return build_output(case, trial, result.value, elapsed_ms(start))

    async def aclose(self) -> None:
        """Refuse further calls, release the pool and undo this target's import.

        Calls already running are abandoned on daemon threads; they never delay exit.
        """
        self._closed = True
        self._pool.shutdown()
        changes, self._changes = self._changes, None
        if changes is not None:
            release(changes)
