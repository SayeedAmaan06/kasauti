"""What every command shares: one-line errors, exit codes and logging.

Errors reach the user as ``kasauti: error: <message>`` on stderr, one line per
problem, never a traceback. Messages come from the modules' own exceptions,
which by contract carry no case input, model output or secret; an unexpected
exception is reported by its type only.
"""

from __future__ import annotations

import functools
import json
import logging
import sys
from collections.abc import Callable
from typing import ParamSpec, TextIO, TypeVar

import typer
from pydantic import ValidationError

from kasauti.cache import CacheDirError, CacheTrackingError
from kasauti.clients.errors import ModelClientError
from kasauti.config import ConfigError
from kasauti.files import CliError
from kasauti.judge.calibration import CalibrationError
from kasauti.loader import CaseFileError, UnsafeGlobError
from kasauti.models import EXIT_ERROR, UnsupportedSchemaVersion
from kasauti.packs.registry import PackNotFound
from kasauti.perturb.variant_cache import VariantCacheMiss

PREFIX = "kasauti:"
EXIT_INTERRUPTED = 130
P = ParamSpec("P")
R = TypeVar("R")

# Exceptions whose text is written to be shown: file names, lines and reasons only.
# Plain ``ValueError`` is here because the config, case, rubric, label and check
# loaders raise it with value-free messages; the decoding errors below are not.
KNOWN_ERRORS: tuple[type[Exception], ...] = (
    ConfigError,
    CaseFileError,
    UnsafeGlobError,
    UnsupportedSchemaVersion,
    CacheDirError,
    CacheTrackingError,
    PackNotFound,
    ModelClientError,
    CalibrationError,
    VariantCacheMiss,
    ValueError,
)
# ValueError subclasses whose text can quote the data being decoded: shown by type only.
_QUOTING_ERRORS: tuple[type[Exception], ...] = (UnicodeError, json.JSONDecodeError)


class _StderrHandler(logging.StreamHandler[TextIO]):
    """Writes to whatever ``sys.stderr`` is now, so a swapped stream never goes stale."""

    @property
    def stream(self) -> TextIO:
        return sys.stderr

    @stream.setter
    def stream(self, _value: TextIO) -> None:
        return


_HANDLER = _StderrHandler()
_HANDLER.setFormatter(logging.Formatter(f"{PREFIX} %(levelname)s: %(name)s: %(message)s"))
_LOGGER = logging.getLogger("kasauti")


def setup_logging(verbose: bool) -> None:
    """Log Kasauti's own records to stderr: warnings by default, everything with -v."""
    _LOGGER.setLevel(logging.DEBUG if verbose else logging.WARNING)
    if _HANDLER not in _LOGGER.handlers:
        _LOGGER.addHandler(_HANDLER)


def _verbose() -> bool:
    return _LOGGER.isEnabledFor(logging.DEBUG)


def error_line(message: str) -> None:
    for line in message.splitlines() or [message]:
        typer.echo(f"{PREFIX} error: {line}", err=True)


def warning_line(message: str) -> None:
    typer.echo(f"{PREFIX} warning: {message}", err=True)


def _message(exc: Exception) -> str:
    """The one-line text for an exception, never quoting data it was decoding."""
    if isinstance(exc, CliError):
        return str(exc)
    if isinstance(exc, ValidationError):
        # Its text would echo the offending values: field locations only.
        locs = sorted({".".join(str(p) for p in e["loc"]) or "value" for e in exc.errors()})
        return f"invalid {exc.title}: {', '.join(locs)}"
    if isinstance(exc, (*_QUOTING_ERRORS, KeyError)):
        return f"{type(exc).__name__} while reading input; rerun with -v for details"
    if isinstance(exc, KNOWN_ERRORS):
        return str(exc) or type(exc).__name__
    if isinstance(exc, OSError):
        where = f" ({exc.filename})" if exc.filename else ""
        return f"{type(exc).__name__}{where}: {exc.strerror or 'operating system error'}"
    return f"unexpected {type(exc).__name__}; rerun with -v for details"


def guarded(func: Callable[P, R]) -> Callable[P, R]:
    """Turn every failure into one-line errors and exit code 2 (or the error's own)."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return func(*args, **kwargs)
        except typer.Exit:
            raise
        except KeyboardInterrupt:
            error_line("interrupted")
            raise typer.Exit(EXIT_INTERRUPTED) from None
        except Exception as exc:
            if _verbose():
                _LOGGER.debug("command failed", exc_info=True)
            error_line(_message(exc))
            code = exc.exit_code if isinstance(exc, CliError) else EXIT_ERROR
            raise typer.Exit(code) from None

    return wrapper
