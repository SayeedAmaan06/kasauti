"""Find the judge checks among built checks without importing the judge stack.

``kasauti.judge.check`` pulls in jsonschema and the HTTP client. A ``JudgeCheck`` can
exist only once that module is imported, so while it is not in ``sys.modules`` no
check can be one, and commands on a suite with no judge never load it.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from typing import TYPE_CHECKING, cast

from kasauti.protocols import Check

if TYPE_CHECKING:
    from kasauti.judge.check import JudgeCheck

JUDGE_MODULE = "kasauti.judge.check"


def judge_checks(checks: Iterable[Check]) -> list[JudgeCheck]:
    """The checks that are ``JudgeCheck`` instances, in order."""
    module = sys.modules.get(JUDGE_MODULE)
    found = getattr(module, "JudgeCheck", None)  # None while the module is still importing
    if found is None:
        return []
    judge_type = cast("type[JudgeCheck]", found)
    return [c for c in checks if isinstance(c, judge_type)]
