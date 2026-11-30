"""Importing every pack must not import Pillow: it is an optional extra."""

from __future__ import annotations

import subprocess
import sys

PROBE = """
import sys
from kasauti.packs.registry import load_packs

packs = load_packs()
for pack in packs.values():
    pack.checks()
    pack.perturbations()
    pack.mutators()
    pack.template()
import kasauti.packs.extraction.perturbations  # noqa: F401
assert set(packs) >= {"agent", "classification", "extraction", "generation"}, sorted(packs)
assert "PIL" not in sys.modules, "a pack imported PIL"
print("ok")
"""


def test_importing_every_pack_does_not_import_pillow() -> None:
    result = subprocess.run(
        [sys.executable, "-c", PROBE], capture_output=True, text=True, check=False, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
