"""A bounded pool of daemon threads for sync ``python`` target functions.

``concurrent.futures`` joins its workers at interpreter exit, so one call that
hangs past its timeout would keep the CLI alive after it printed its verdict.
These workers are daemon threads, never joined: an abandoned call dies with the
process. At most ``workers`` calls run at once; the rest wait in a queue.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger("kasauti.targets.daemonpool")


class RaisedBaseException(Exception):
    """Carries a ``SystemExit`` or ``KeyboardInterrupt`` raised by the function, so it
    reaches the caller as an ordinary exception instead of stopping the event loop."""

    def __init__(self, original: BaseException) -> None:
        super().__init__(type(original).__name__)
        self.original = original


@dataclass(frozen=True)
class _Job:
    function: Callable[[Any], Any]
    argument: Any
    future: asyncio.Future[Any]
    loop: asyncio.AbstractEventLoop


def _settle(future: asyncio.Future[Any], value: Any, error: BaseException | None) -> None:
    """Runs on the event loop: a future the caller already gave up on stays as it is."""
    if future.done():
        return
    if error is not None:
        future.set_exception(error)
    else:
        future.set_result(value)


def _cancel(future: asyncio.Future[Any]) -> None:
    if not future.done():
        future.cancel()


def _post(job: _Job, callback: Callable[..., None], *args: Any) -> None:
    try:
        job.loop.call_soon_threadsafe(callback, job.future, *args)
    except RuntimeError:
        # The loop closed while the call ran: nobody is waiting for the result.
        log.debug("event loop closed before a python target call finished")


class DaemonPool:
    """Runs ``function(argument)`` on at most ``workers`` daemon threads."""

    def __init__(self, workers: int, name_prefix: str) -> None:
        self._workers = workers
        self._prefix = name_prefix
        self._jobs: queue.SimpleQueue[_Job | None] = queue.SimpleQueue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._closed = False

    def _ensure_started(self) -> None:
        with self._lock:
            while len(self._threads) < self._workers:
                name = f"{self._prefix}_{len(self._threads)}"
                thread = threading.Thread(target=self._work, name=name, daemon=True)
                thread.start()
                self._threads.append(thread)

    def submit(self, function: Callable[[Any], Any], argument: Any) -> asyncio.Future[Any]:
        """A future for the call's result; cancelled at once when the pool is closed."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        if self._closed:
            future.cancel()
            return future
        self._ensure_started()
        self._jobs.put(_Job(function, argument, future, loop))
        return future

    def _work(self) -> None:
        while (job := self._jobs.get()) is not None:
            if self._closed:
                _post(job, _cancel)
                continue
            try:
                value = job.function(job.argument)
            except Exception as exc:
                _post(job, _settle, None, exc)
            except BaseException as exc:
                _post(job, _settle, None, RaisedBaseException(exc))
            else:
                _post(job, _settle, value, None)

    def shutdown(self) -> None:
        """Cancel queued calls and let idle workers exit. Running calls are abandoned."""
        with self._lock:
            self._closed = True
            count = len(self._threads)
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                break
            if job is not None:
                _post(job, _cancel)
        for _ in range(count):
            self._jobs.put(None)
