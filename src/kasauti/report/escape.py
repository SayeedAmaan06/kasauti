"""Make suite-supplied text inert inside a GitHub comment.

Case ids, metric names, reasons and notes come from a suite, which a pull request
can change. Everything such a string carries is rendered as plain text: no HTML,
no markdown emphasis, links, tables or headings, no autolinks, no ``@mentions``
and no ``#123`` references.
"""

from __future__ import annotations

import html
import re

# Cap on one escaped value before expansion, so one value cannot eat the body.
MAX_TEXT = 160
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
_UNSAFE = re.compile(
    "[" + "".join(f"{re.escape(chr(lo))}-{re.escape(chr(hi))}" for lo, hi in _UNSAFE_RANGES) + "]+"
)
# Characters that start markdown syntax (emphasis, code, links, tables, math).
_MARKDOWN = re.compile(r"([\\`*_\[\]!|~#$])")
# A mention (``@name``, an email) or an issue reference (``#12``).
_MENTION = re.compile(r"([@#])(?=\w)")
_SCHEME = re.compile(r"://")
_WWW = re.compile(r"(www)\.", re.IGNORECASE)


def escape_text(text: str, max_len: int = MAX_TEXT) -> str:
    """Return ``text`` as one line of inert markdown, at most ``max_len`` source chars."""
    flat = _UNSAFE.sub(" ", text).strip()
    if len(flat) > max_len:
        flat = flat[: max_len - 1] + ELLIPSIS
    out = html.escape(flat, quote=False)
    out = _MENTION.sub(rf"\1{ZERO_WIDTH}", out)
    out = _SCHEME.sub(f":{ZERO_WIDTH}//", out)
    out = _WWW.sub(rf"\1{ZERO_WIDTH}.", out)
    return _MARKDOWN.sub(r"\\\1", out)


_MARKER_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def marker_token(text: str) -> str:
    """Reduce ``text`` to characters that are safe inside an HTML comment."""
    return _MARKER_SAFE.sub("_", text)[:MAX_TEXT] or "_"
