"""Errors raised by model clients.

Messages carry no secret, no prompt and no model output: only a short reason and,
where there is one, an HTTP status code.
"""

from __future__ import annotations


class ModelClientError(RuntimeError):
    """A model call failed. The text is safe to log and show."""
