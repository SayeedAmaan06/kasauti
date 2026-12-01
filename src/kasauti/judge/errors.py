"""Judge exceptions, importable without the judge's HTTP and JSON Schema stack.

``kasauti.judge.calibration`` re-exports both: that is their public home. The command
line catches them on every command, so they live where importing them is cheap.
"""

from __future__ import annotations


class CalibrationError(RuntimeError):
    """The judge could not produce a verdict on some labels."""


class CalibrationFileError(ValueError):
    """A calibration file is missing, unreadable, not UTF-8 or not a valid calibration."""
