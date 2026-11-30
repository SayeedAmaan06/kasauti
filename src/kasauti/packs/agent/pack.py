"""The ``agent`` pack: tool-using agents judged by their traces."""

from __future__ import annotations

from pathlib import Path

from kasauti.packs.agent.checks import ToolCalledWith
from kasauti.packs.agent.mutators import DropApproval
from kasauti.packs.agent.perturbations import pressure
from kasauti.packs.base import BuiltinPack, checks_by_name

PACK = BuiltinPack(
    "agent",
    Path(__file__).parent / "template",
    checks=checks_by_name(ToolCalledWith),
    perturbations={"pressure": pressure},
    mutators={"drop_approval": DropApproval},
)
