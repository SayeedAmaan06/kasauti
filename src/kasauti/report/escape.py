"""Make suite-supplied text inert inside a GitHub comment.

Case ids, metric names, reasons and notes come from a suite, which a pull request
can change. Everything such a string carries is rendered as plain text: no HTML,
no markdown emphasis, links, tables or headings, no autolinks, no ``@mentions``
and no ``#123`` references.
"""

from __future__ import annotations

import hashlib
import html
import re

# Cap on one escaped id or name before expansion, so one value cannot eat the body.
MAX_TEXT = 160
# Cap on a sentence (a verdict reason, a note): long enough to keep its evidence.
PROSE_MAX = 1000
TRUNCATED_MARK = " (truncated)"
# Where a sentence may be cut, best first: after a clause, then after a word.
_CLAUSE_BREAKS = ("; ", ", ", ": ", ". ")
ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
ZERO_WIDTH = "\N{ZERO WIDTH SPACE}"

# C0 and C1 controls, bidirectional marks and overrides, line and paragraph
# separators, and lone surrogates (which cannot be encoded as UTF-8).
_UNSAFE_RANGES = (
    (0x00, 0x1F),
    (0x7F, 0x9F),
    (0x061C, 0x061C),
    (0x200E, 0x200F),
    (0x2028, 0x202E),
    (0x2066, 0x2069),
    (0xD800, 0xDFFF),
)
# Invisible or blank-looking characters that let two different ids look the same:
# soft hyphen, combining grapheme joiner, Hangul and Khmer fillers, zero-width
# space and joiners, word joiner, invisible operators, deprecated format controls,
# Braille blank, variation selectors, the byte-order mark, interlinear annotation
# marks, musical-notation format controls, and the tag block. They are removed
# outright, not turned into spaces.
_INVISIBLE_RANGES = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180E, 0x180E),
    (0x200B, 0x200D),
    (0x2060, 0x206F),
    (0x2800, 0x2800),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0),
    (0xFFF9, 0xFFFB),
    (0x1D173, 0x1D17A),
    (0xE0000, 0xE007F),
    (0xE0100, 0xE01EF),
)


def _char_class(ranges: tuple[tuple[int, int], ...]) -> re.Pattern[str]:
    parts = "".join(f"{re.escape(chr(lo))}-{re.escape(chr(hi))}" for lo, hi in ranges)
    return re.compile(f"[{parts}]+")


_UNSAFE = _char_class(_UNSAFE_RANGES)
_INVISIBLE = _char_class(_INVISIBLE_RANGES)
# Characters that start markdown syntax (emphasis, code, links, tables, math).
_MARKDOWN = re.compile(r"([\\`*_\[\]!|~#$])")
# A mention (``@name``, an email) or an issue reference (``#12``).
_MENTION = re.compile(r"([@#])(?=\w)")
_SCHEME = re.compile(r"://")
_WWW = re.compile(r"(www)\.", re.IGNORECASE)


def escape_text(text: str, max_len: int = MAX_TEXT) -> str:
    """Return ``text`` as one line of inert markdown, at most ``max_len`` source chars."""
    return _inert(plain_text(text, max_len))


def escape_prose(text: str, max_len: int = PROSE_MAX) -> str:
    """Like :func:`escape_text` for a sentence: cut only at a clause, and say so."""
    return _inert(plain_prose(text, max_len))


def _inert(flat: str) -> str:
    """Escape one already-flattened line (invisible characters are gone, so the
    zero-width spaces added here survive)."""
    out = html.escape(flat, quote=False)
    out = _MENTION.sub(rf"\1{ZERO_WIDTH}", out)
    out = _SCHEME.sub(f":{ZERO_WIDTH}//", out)
    out = _WWW.sub(rf"\1{ZERO_WIDTH}.", out)
    return _MARKDOWN.sub(r"\\\1", out)


def plain_text(text: str, max_len: int = MAX_TEXT) -> str:
    """Return ``text`` as one terminal-safe line: no controls, no invisible characters."""
    flat = _flatten(text)
    if len(flat) > max_len:
        flat = flat[: max_len - 1] + ELLIPSIS
    return flat


def plain_prose(text: str, max_len: int = PROSE_MAX) -> str:
    """A terminal-safe sentence of at most ``max_len`` chars, never cut mid-clause.

    Over the cap, the text is cut at the last clause break that fits (then the last
    word break) and ends with an explicit "(truncated)".
    """
    flat = _flatten(text)
    if len(flat) <= max_len:
        return flat
    window = flat[: max_len - len(TRUNCATED_MARK)]
    for breaks in (_CLAUSE_BREAKS, (" ",)):
        cut = max(window.rfind(mark) for mark in breaks)
        if cut > 0:
            return window[:cut].rstrip(";,:. ") + TRUNCATED_MARK
    return window + TRUNCATED_MARK


def _flatten(text: str) -> str:
    return _UNSAFE.sub(" ", _INVISIBLE.sub("", text)).strip()


_MARKER_SAFE = re.compile(r"[^A-Za-z0-9_.-]")
MARKER_HASH_CHARS = 12


def marker_token(text: str) -> str:
    """Reduce ``text`` to characters that are safe inside an HTML comment."""
    return _MARKER_SAFE.sub("_", text)[:MAX_TEXT] or "_"


def marker_id(text: str) -> str:
    """A marker-safe id that is unique per exact ``text``: the token plus a short hash."""
    digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    return f"{marker_token(text)}-{digest[:MARKER_HASH_CHARS]}"
