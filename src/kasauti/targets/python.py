"""The ``python`` target: call ``module:function(input)``, sync or async.

``cwd`` is put on ``sys.path`` so a project module imports. The function is
imported on first call, so a bad spec becomes ``CaseOutput.error``. A sync
function runs in a worker thread; on timeout the call returns an error, but
Python cannot stop the thread, so it may run on in the background (and briefly
push real in-flight work above the runner's concurrency cap). The function runs
in-process with the full environment: use a ``command`` target for isolation.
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
from pathlib import Path
from typing import Any

from kasauti.models import Case, CaseOutput, TargetSpec
from kasauti.targets.envelope import build_output, elapsed_ms, error_output, now

log = logging.getLogger("kasauti.targets.python")
_IMPORT_LOCK = threading.Lock()


class LoadError(ValueError):
    """The ``module:function`` spec does not name a callable."""


def load_function(spec: str, cwd: Path) -> Callable[..., Any]:
    module_name, sep, attr = spec.partition(":")
    if not sep or not module_name or not attr:
        raise LoadError("python target function must look like 'module:function'")
    root = str(cwd.resolve())
    with _IMPORT_LOCK:
        if root not in sys.path:
            sys.path.insert(0, root)
        try:
            module = importlib.import_module(module_name)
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
    def __init__(self, spec: TargetSpec, cwd: Path) -> None:
        self._spec = spec
        self._cwd = cwd
        self._function: Callable[..., Any] | None = None

    def _resolve(self) -> Callable[..., Any]:
        if self._function is None:
            self._function = load_function(self._spec.function or "", self._cwd)
        return self._function

    async def _invoke(self, function: Callable[..., Any], case_input: dict[str, Any]) -> Any:
        if inspect.iscoroutinefunction(function):
            return await function(case_input)
        result = await asyncio.to_thread(function, case_input)
        if inspect.isawaitable(result):
            return await result
        return result

    async def call(self, case: Case, trial: int) -> CaseOutput:
        start = now()
        try:
            function = self._resolve()
        except LoadError as exc:
            return error_output(case, trial, str(exc), elapsed_ms(start))
        case_input = copy.deepcopy(case.input)
        try:
            raw = await asyncio.wait_for(self._invoke(function, case_input), self._spec.timeout_s)
        except TimeoutError:
            message = f"python target timed out after {self._spec.timeout_s:g}s"
            return error_output(case, trial, message, elapsed_ms(start))
        except (Exception, SystemExit) as exc:
            log.debug("python target raised %s", type(exc).__name__)
            message = f"python target raised {type(exc).__name__}"
            return error_output(case, trial, message, elapsed_ms(start))
        return build_output(case, trial, raw, elapsed_ms(start))

    async def aclose(self) -> None:
        return None
