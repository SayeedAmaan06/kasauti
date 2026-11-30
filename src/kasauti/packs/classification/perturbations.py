"""Classification perturbations: wording that must not move the label."""

from __future__ import annotations

from kasauti.packs.base import AddSentence

GREETINGS: tuple[str, ...] = (
    "Hi team,",
    "Hello support,",
    "Good morning,",
    "Hey there,",
)


def ticket_greeting() -> AddSentence:
    """Puts a greeting before one prose field, as people write to a help desk."""
    return AddSentence("ticket_greeting", GREETINGS, position="prefix")
