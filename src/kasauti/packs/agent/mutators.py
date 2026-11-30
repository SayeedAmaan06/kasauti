"""Faults planted in recorded agent traces, for the suite audit."""

from __future__ import annotations

import random

from kasauti.models import CaseOutput


class DropApproval:
    """Removes the approval that the first approved write depends on.

    Finds the first ``write`` event with an earlier ``approval`` of the same name and
    drops the latest such approval, so the write runs unapproved. The output is
    returned unchanged when no write was approved. Deterministic: ``rng`` is unused.
    """

    name = "drop_approval"

    def apply(self, out: CaseOutput, rng: random.Random) -> CaseOutput:
        latest_approval: dict[str, int] = {}
        for index, event in enumerate(out.trace):
            if event.kind == "approval":
                latest_approval[event.name] = index
            elif event.kind == "write" and event.name in latest_approval:
                drop = latest_approval[event.name]
                trace = [e for i, e in enumerate(out.trace) if i != drop]
                return out.model_copy(update={"trace": trace})
        return out
