"""``python -m kasauti``: the same command line as the ``kasauti`` script."""

from __future__ import annotations

from kasauti.cli import app

if __name__ == "__main__":
    app(prog_name="kasauti")
