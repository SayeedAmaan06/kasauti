"""The ``classification`` pack: one label per input, from a fixed set."""

from __future__ import annotations

from pathlib import Path

from kasauti.packs.base import BuiltinPack, checks_by_name
from kasauti.packs.classification.checks import LabelInSet
from kasauti.packs.classification.mutators import LabelSwap
from kasauti.packs.classification.perturbations import ticket_greeting

PACK = BuiltinPack(
    "classification",
    Path(__file__).parent / "template",
    checks=checks_by_name(LabelInSet),
    perturbations={"ticket_greeting": ticket_greeting},
    mutators={"label_swap": LabelSwap},
)
