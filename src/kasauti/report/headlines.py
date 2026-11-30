"""The one-line verdict headlines, shared by the PR comment and the terminal summary.

Kept apart from ``markdown`` so the terminal summary does not import the GitHub client.
"""

from __future__ import annotations

from kasauti.models import Status

HEADLINES: dict[Status, str] = {
    "pass": "PASS: no blocking change found",
    "warn": "WARN: a drop was seen but the evidence is weak; this does not block",
    "fail": "FAIL: this change blocks the merge",
    "error": "ERROR: too many errors to judge this change",
}
