"""Cases that worked in base and that head lost to errors.

A case whose every head trial errored leaves the pairing, so its loss shows up only in
the error rate. Under ``max_error_rate`` that would read as a pass, and a crash on the
hardest inputs is exactly what a gate must not miss: ``Comparison.errored_in_head_only``
lists such cases and the gate warns on them.
"""

from __future__ import annotations

from kasauti.aggregate import error_dropped_cases
from kasauti.models import RunResult
from kasauti.run_index import errored_outputs


def scored_cases(run: RunResult) -> frozenset[str]:
    """Ids of cases with at least one non-errored trial that produced a check result."""
    errored = errored_outputs(run)
    return frozenset(
        s.case_id for s in run.scores if s.results and (s.case_id, s.trial) not in errored
    )


def errored_in_head_only(base: RunResult, head: RunResult) -> list[str]:
    """Sorted ids of cases scored in base whose every head trial errored."""
    return sorted(set(error_dropped_cases(head)) & scored_cases(base))
