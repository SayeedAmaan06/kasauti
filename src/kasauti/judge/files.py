"""Reading judge input files (rubrics, labels, calibrations) with clear errors.

Files are read as ``utf-8-sig``: UTF-8 that also accepts the byte-order mark many
spreadsheets and editors write. An unreadable or non-UTF-8 file raises the caller's
error class naming the file, never its contents.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from pydantic import ValidationError


def invalid_fields(exc: ValidationError, known: Iterable[str]) -> str:
    """The known field names a validation error points at, never values or unknown keys.

    A key the file invented is reported as ``unknown key``, because its name is file
    content too.
    """
    allowed = set(known)
    names = {
        str(err["loc"][0]) if str(err["loc"][0]) in allowed else "unknown key"
        for err in exc.errors()
        if err["loc"]
    }
    return ", ".join(sorted(names)) or "object"


def read_text(path: Path, error: type[ValueError], *, newline: str | None = None) -> str:
    """The whole text of ``path``, or ``error`` naming the file.

    ``newline=""`` keeps line endings untranslated, as the csv module needs.
    """
    problem = ""
    try:
        with path.open(encoding="utf-8-sig", newline=newline) as handle:
            return handle.read()
    except UnicodeDecodeError:
        problem = "not UTF-8 text"
    except OSError as exc:
        problem = f"cannot read the file ({type(exc).__name__})"
    # Raised outside the except blocks, so no exception context is attached.
    raise error(f"{path.name}: {problem}")
