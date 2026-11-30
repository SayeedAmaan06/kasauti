"""The ``generation`` pack: free text written from a request and its sources."""

from __future__ import annotations

from pathlib import Path

from kasauti.packs.base import BuiltinPack, checks_by_name
from kasauti.packs.generation.checks import IncludesExpected, LengthWithin, MustInclude
from kasauti.packs.generation.mutators import PlantClaim
from kasauti.packs.generation.perturbations import polite_prefix

PACK = BuiltinPack(
    "generation",
    Path(__file__).parent / "template",
    checks=checks_by_name(LengthWithin, MustInclude, IncludesExpected),
    perturbations={"polite_prefix": polite_prefix},
    mutators={"plant_claim": PlantClaim},
)
