"""The ``extraction`` pack: invoices and other documents read into fields."""

from __future__ import annotations

from pathlib import Path

from kasauti.packs.base import BuiltinPack, checks_by_name
from kasauti.packs.extraction.checks import GstinValid, LineItemsSum
from kasauti.packs.extraction.mutators import CorruptGstin, ShiftAmount
from kasauti.packs.extraction.perturbations import ImageCompress, ImageRotate

PACK = BuiltinPack(
    "extraction",
    Path(__file__).parent / "template",
    checks=checks_by_name(GstinValid, LineItemsSum),
    perturbations={"image_rotate": ImageRotate, "image_compress": ImageCompress},
    mutators={"corrupt_gstin": CorruptGstin, "shift_amount": ShiftAmount},
)
