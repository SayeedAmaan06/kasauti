"""Rule-based perturbation operators: make an invariance case from a real one.

Each operator implements :class:`kasauti.protocols.Perturbation`. They act on the
string values inside ``Case.input``, recursively, and never on keys. Only prose
(a string of two or more words with a letter in it) is touched, so codes, ids and
numbers kept as strings stay exactly as they were. Inside prose, ``typos`` and
``casing`` also leave identifier tokens alone (see :func:`is_identifier`): a PAN,
GSTIN, invoice number, acronym, email, URL or path keeps its exact spelling, because
changing it changes the meaning. ``apply`` returns ``None`` when
the case has nothing to perturb. No operator here calls a model.

Dict keys are visited in sorted order, so the result for a seed does not depend on
the insertion order of the input.
"""

from __future__ import annotations

import json
import random
import re
import string
from collections.abc import Callable
from typing import Any

from kasauti.models import Case
from kasauti.protocols import Perturbation

PathPart = str | int
Path = tuple[PathPart, ...]
TextEdit = Callable[[str, random.Random], str]

# Words per extra typo: a ten-word sentence gets one typo, a thirty-word one three.
WORDS_PER_TYPO = 10


def capitalize_word(word: str) -> str:
    """Upper-case the first character, lower-case the rest: ``don't`` gives ``Don't``."""
    return word[:1].upper() + word[1:].lower()


CASE_MODES: tuple[Callable[[str], str], ...] = (
    str.lower,
    str.upper,
    capitalize_word,
    str.swapcase,
)
DISTRACTOR_SENTENCES: tuple[str, ...] = (
    "The weather was pleasant this morning.",
    "Our office is closed on public holidays.",
    "Please ignore the coffee stain on the corner.",
    "This note was typed on a new keyboard.",
    "The courier usually arrives after lunch.",
)
DISTRACTOR_KEY = "note"
_TOKEN = re.compile(r"\S+")
_EDGE_PUNCTUATION = string.punctuation


def is_prose(text: str) -> bool:
    """True for text worth perturbing: two or more words and at least one letter."""
    return len(text.split()) >= 2 and any(c.isalpha() for c in text)


def string_paths(value: Any, prefix: Path = ()) -> list[Path]:
    """Paths of every string leaf, visiting dict keys in sorted order."""
    if isinstance(value, str):
        return [prefix]
    if isinstance(value, dict):
        return [p for k in sorted(value, key=str) for p in string_paths(value[k], (*prefix, k))]
    if isinstance(value, list):
        return [p for i, item in enumerate(value) for p in string_paths(item, (*prefix, i))]
    return []


def prose_paths(value: Any) -> list[Path]:
    return [p for p in string_paths(value) if is_prose(_read(value, p))]


def _read(value: Any, path: Path) -> Any:
    for part in path:
        value = value[part]
    return value


def replace_at(value: Any, path: Path, edit: Callable[[Any], Any]) -> Any:
    """A copy of ``value`` with the leaf at ``path`` replaced by ``edit(leaf)``."""
    if not path:
        return edit(value)
    head, rest = path[0], path[1:]
    if isinstance(value, dict):
        return {k: replace_at(v, rest, edit) if k == head else v for k, v in value.items()}
    return [replace_at(v, rest, edit) if i == head else v for i, v in enumerate(value)]


def _edit_prose(case: Case, rng: random.Random, edit: TextEdit) -> Case | None:
    paths = prose_paths(case.input)
    new_input: Any = case.input
    for path in paths:
        new_input = replace_at(new_input, path, lambda text: edit(text, rng))
    if new_input == case.input:
        return None
    return case.model_copy(update={"input": new_input})


# --------------------------------------------------------------------------
# Text edits
# --------------------------------------------------------------------------


def is_identifier(token: str) -> bool:
    """True for a token that names something exactly, so a typo or case change alters meaning.

    That is a token with a digit (a PAN, GSTIN or invoice number), an all-upper-case
    word longer than three letters (an acronym or a code), or anything shaped like an
    email address, URL or file path.
    """
    if any(c.isdigit() for c in token):
        return True
    core = token.strip(_EDGE_PUNCTUATION)
    if core.isupper() and len(core) > 3:
        return True
    return "@" in token or "/" in token or "\\" in token or token.lower().startswith("www.")


def _editable_letters(text: str) -> list[int]:
    """Indexes of letters that sit in tokens which are not identifiers."""
    return [
        match.start() + offset
        for match in _TOKEN.finditer(text)
        if not is_identifier(match.group())
        for offset, char in enumerate(match.group())
        if char.isalpha()
    ]


def _map_words(text: str, edit: Callable[[str], str]) -> str:
    """Apply ``edit`` to every token that is not an identifier; whitespace is kept."""
    return _TOKEN.sub(lambda m: m.group() if is_identifier(m.group()) else edit(m.group()), text)


def _one_typo(text: str, rng: random.Random) -> str:
    """Swap, drop or double one letter of a non-identifier word. Digits are never touched."""
    letters = _editable_letters(text)
    if not letters:
        return text
    i = rng.choice(letters)
    kind = rng.choice(("swap", "drop", "double"))
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if kind == "swap" and nxt.isalpha() and nxt != text[i]:
        return text[:i] + nxt + text[i] + text[i + 2 :]
    if kind == "drop":
        return text[:i] + text[i + 1 :]
    return text[:i] + text[i] + text[i:]


def typo_text(text: str, rng: random.Random) -> str:
    count = 1 + len(text.split()) // WORDS_PER_TYPO
    for _ in range(count):
        text = _one_typo(text, rng)
    return text


def casing_text(text: str, rng: random.Random) -> str:
    """Apply one case mode chosen by ``rng`` to every non-identifier word.

    Falls through to the next mode if the chosen one changes nothing.
    """
    start = rng.randrange(len(CASE_MODES))
    for offset in range(len(CASE_MODES)):
        changed = _map_words(text, CASE_MODES[(start + offset) % len(CASE_MODES)])
        if changed != text:
            return changed
    return text


def whitespace_text(text: str, rng: random.Random) -> str:
    """Double one inner space and pad one end. Words are unchanged."""
    spaces = [i for i, c in enumerate(text) if c == " "]
    if spaces:
        i = rng.choice(spaces)
        text = text[:i] + "  " + text[i + 1 :]
    return f" {text}" if rng.random() < 0.5 else f"{text} "


# --------------------------------------------------------------------------
# Operators
# --------------------------------------------------------------------------


class TextOperator:
    """Applies one text edit to every prose string in the input."""

    def __init__(self, name: str, edit: TextEdit) -> None:
        self.name = name
        self._edit = edit

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        return _edit_prose(case, rng, self._edit)


def _reorder(value: Any, rng: random.Random) -> Any:
    if isinstance(value, dict):
        keys = sorted(value, key=str)
        rng.shuffle(keys)
        if len(keys) > 1 and keys == list(value):
            keys = keys[1:] + keys[:1]
        return {k: _reorder(value[k], rng) for k in keys}
    if isinstance(value, list):
        return [_reorder(item, rng) for item in value]
    return value


class FieldOrder:
    """Reorders the keys of every dict. The input stays equal as JSON."""

    name = "field_order"

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        new_input = _reorder(case.input, rng)
        if json.dumps(new_input) == json.dumps(case.input):
            return None
        return case.model_copy(update={"input": new_input})


class Distractor:
    """Appends an irrelevant sentence to one prose string, or adds an irrelevant field."""

    name = "distractor"

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        if not case.input:
            return None
        sentence = rng.choice(DISTRACTOR_SENTENCES)
        paths = prose_paths(case.input)
        if paths:
            path = rng.choice(paths)
            new_input = replace_at(case.input, path, lambda text: f"{text} {sentence}")
        else:
            new_input = {**case.input, _free_key(case.input): sentence}
        return case.model_copy(update={"input": new_input})


def _free_key(mapping: dict[str, Any]) -> str:
    key, n = DISTRACTOR_KEY, 1
    while key in mapping:
        n += 1
        key = f"{DISTRACTOR_KEY}_{n}"
    return key


OPERATORS: dict[str, Callable[[], Perturbation]] = {
    "typos": lambda: TextOperator("typos", typo_text),
    "casing": lambda: TextOperator("casing", casing_text),
    "whitespace": lambda: TextOperator("whitespace", whitespace_text),
    "field_order": FieldOrder,
    "distractor": Distractor,
}
"""Rule-based operators by name. Packs add theirs through ``generate(..., extra=...)``."""
