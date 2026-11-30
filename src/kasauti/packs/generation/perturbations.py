"""Generation perturbations: phrasing that must not change what a good answer contains."""

from __future__ import annotations

from kasauti.packs.base import AddSentence

POLITE_PREFIXES: tuple[str, ...] = (
    "Please help with this:",
    "Could you do the following?",
    "Quick request:",
)


def polite_prefix() -> AddSentence:
    """Puts a polite opener before one prose field of the request."""
    return AddSentence("polite_prefix", POLITE_PREFIXES, position="prefix")
