"""The ``python`` target: call ``module:function(input)``, sync or async.

The function is imported on first call, so a bad spec becomes
``CaseOutput.error``. Its module is loaded from the target's own ``cwd``: when a
module of that name was already loaded from another target root (base and head
checkouts in one process), it and its submodules are evicted and imported again,
so each root runs its own code.

A sync function runs on a thread pool owned by the target and sized to its
concurrency, shut down in ``aclose``. On timeout the call returns an error, but
Python cannot stop the thread, so it may run on in the background and hold one
of the target's own workers; it never starves the event loop's default pool.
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
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import ModuleType
from typing import Any

from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets.envelope import build_output, elapsed_ms, error_output, now
from kasauti.targets.retry import Attempt, Sleep, with_retries

log = logging.getLogger("kasauti.targets.python")
_IMPORT_LOCK = threading.Lock()
# Every root a python target has imported from, so only modules loaded from one
# of them (never the standard library or site-packages) are ever evicted.
_TARGET_ROOTS: set[Path] = set()
THREAD_NAME_PREFIX = "kasauti-python-target"
# Never evicted, even under a target root: the interpreter's own environment
# (a project .venv included) and Kasauti itself.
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


def _evict_foreign(root: Path) -> None:
    """Drop every module loaded from another target root, so ``root`` imports its own.

    This covers the target's package and any sibling helper it imports. A
    function that imports lazily at call time still resolves against whichever
    root is first on ``sys.path`` then; run base and head in separate processes
    for full isolation.
    """
    foreign = [
        name
        for name, module in list(sys.modules.items())
        if isinstance(module, ModuleType) and _module_root(module) not in (None, root)
    ]
    for name in foreign:
        del sys.modules[name]
    if foreign:
        log.debug("re-importing %d modules that another target root had loaded", len(foreign))


def _import_from(module_name: str, root: Path) -> ModuleType:
    """Import ``module_name`` with ``root`` first on ``sys.path``. Caller holds the lock."""
    _TARGET_ROOTS.add(root)
    root_str = str(root)
    if root_str in sys.path:
        sys.path.remove(root_str)
    sys.path.insert(0, root_str)
    _evict_foreign(root)
    importlib.invalidate_caches()
    return importlib.import_module(module_name)


def load_function(spec: str, cwd: Path) -> Callable[..., Any]:
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise LoadError("python target function must look like 'module:function'")
    with _IMPORT_LOCK:
        try:
            module = _import_from(module_name, cwd.resolve())
            function = getattr(module, attr, None)
        except (Exception, SystemExit) as exc:
            # Any failure in user code at import time: name the type, never the message.
            raise LoadError(
                f"could not import python target module: {type(exc).__name__}"
            ) from None
    if function is None or not callable(function):
        raise LoadError("python target attribute is missing or not callable")
    return function  # type: ignore[no-any-return]


class PythonTarget:
    def __init__(self, spec: TargetSpec, cwd: Path, sleep: Sleep = asyncio.sleep) -> None:
        self._spec = spec
        self._cwd = cwd
        self._sleep = sleep
        self._function: Callable[..., Any] | None = None
        self._executor = ThreadPoolExecutor(
            max_workers=spec.concurrency, thread_name_prefix=THREAD_NAME_PREFIX
        )
        self._closed = False

    def _resolve(self) -> Callable[..., Any]:
        if self._function is None:
            self._function = load_function(self._spec.function or "", self._cwd)
        return self._function

    async def _invoke(self, function: Callable[..., Any], case_input: dict[str, Any]) -> Any:
        if inspect.iscoroutinefunction(function):
            return await function(case_input)
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(self._executor, function, case_input)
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
            log.debug("python target raised %s", type(exc).__name__)
            return Attempt(error=f"python target raised {type(exc).__name__}", retryable=True)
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
        """Refuse further calls and release the pool. Threads already running finish alone."""
        self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
