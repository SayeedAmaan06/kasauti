"""Image perturbations for document extraction: a slight rotation and heavy JPEG compression.

They act on every string in ``Case.input`` that names an image file (by suffix),
write a variant image into ``out_dir`` and point the derived case at it. Relative
input paths resolve against ``base_dir`` (default: the working directory), and a
relative ``out_dir`` keeps the new path relative too, matching the rule that paths
are relative to the directory holding ``kasauti.yaml``.

Pillow is imported only when an operator runs: install ``kasauti[image]``.
"""

from __future__ import annotations

import copy
import hashlib
import random
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

from kasauti.models import Case
from kasauti.perturb.operators import replace_at, string_paths

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"})
DEFAULT_VARIANT_DIR = Path(".kasauti") / "variants" / "images"
# Small enough to read, large enough to move an OCR or vision model.
MIN_ANGLE, MAX_ANGLE = 1.5, 6.0
MIN_QUALITY, MAX_QUALITY = 10, 30
_WHITE = (255, 255, 255)
_DIGEST_CHARS = 12
# Keeps variant file names well under the Windows path limit.
_MAX_STEM_CHARS = 40

PILLOW_MISSING = (
    "image perturbations need Pillow, which is not installed; "
    "install it with: pip install 'kasauti[image]'"
)


class ImageSupportMissing(ImportError):
    """Pillow is not installed. The message says to install ``kasauti[image]``."""


class ImageReadError(ValueError):
    """An image named in a case could not be read or its variant written."""


def load_pil() -> ModuleType:
    """``PIL.Image``, imported now. Raises :class:`ImageSupportMissing` without Pillow."""
    try:
        from PIL import Image  # noqa: PLC0415 - optional dependency, imported only when used
    except ImportError as exc:
        raise ImageSupportMissing(PILLOW_MISSING) from exc
    return Image


def _upright(img: Any) -> Any:
    """The image turned as its EXIF orientation says, loaded, so a variant matches the
    orientation a viewer of the original sees. Multi-frame images keep their first frame."""
    from PIL import ImageOps  # noqa: PLC0415 - optional dependency, imported only when used

    img.load()
    return ImageOps.exif_transpose(img)


def _read(value: Any, path: tuple[str | int, ...]) -> Any:
    for part in path:
        value = value[part]
    return value


def _is_local_image(text: str) -> bool:
    """A local file path with an image suffix. URLs and data URIs are not files."""
    if "://" in text or text.startswith("data:"):
        return False
    return Path(text).suffix.lower() in IMAGE_SUFFIXES


def _image_paths(value: Any) -> list[tuple[str | int, ...]]:
    return [p for p in string_paths(value) if _is_local_image(str(_read(value, p)))]


def _constant(value: str) -> Callable[[Any], str]:
    def replace(_old: Any) -> str:
        return value

    return replace


def _field_label(path: tuple[str | int, ...]) -> str:
    return ".".join(str(p) for p in path) or "input"


class ImageOperator:
    """Base for the image operators. Subclasses set ``name`` and implement ``_transform``."""

    name = ""

    def __init__(self, out_dir: Path = DEFAULT_VARIANT_DIR, base_dir: Path | None = None) -> None:
        self.out_dir = out_dir
        self.base_dir = base_dir

    def with_root(self, root: Path) -> ImageOperator:
        """A copy whose relative paths resolve against ``root``, the directory of kasauti.yaml.

        The command line calls this on any perturbation that offers it, so image
        paths in cases follow the same rule as every other path in the config.
        """
        clone = copy.copy(self)
        clone.base_dir = root
        return clone

    def _resolve(self, path: Path) -> Path:
        if path.is_absolute():
            return path
        return (self.base_dir or Path.cwd()) / path

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        """The case pointed at variant images, or ``None`` when no input names an image.

        A named image that is missing or unreadable raises (``FileNotFoundError`` or
        :class:`ImageReadError`) rather than being skipped: a silent skip would hide a
        broken suite. Messages name the input field, never the path.
        """
        paths = _image_paths(case.input)
        if not paths:
            return None
        image = load_pil()
        sources = [self._resolve(Path(_read(case.input, path))) for path in paths]
        for path, source in zip(paths, sources, strict=True):
            if not source.is_file():
                raise FileNotFoundError(
                    f"{self.name}: image at input field {_field_label(path)!r} not found"
                )
        new_input: Any = case.input
        for path, source in zip(paths, sources, strict=True):
            try:
                variant = self._write_variant(image, source, rng)
            except (OSError, ValueError, image.DecompressionBombError) as exc:
                # Pillow's message quotes the file path, so only the type is kept.
                raise ImageReadError(
                    f"{self.name}: image at input field {_field_label(path)!r} could not be "
                    f"read or written: {type(exc).__name__}"
                ) from None
            new_input = replace_at(new_input, path, _constant(variant))
        return case.model_copy(update={"input": new_input})

    def _write_variant(self, image: ModuleType, source: Path, rng: random.Random) -> str:
        data = source.read_bytes()
        with image.open(source) as opened:
            img = _upright(opened)
            variant, suffix, save_args, label = self._transform(image, img, rng)
        digest = hashlib.sha256(data + label.encode("utf-8")).hexdigest()
        stem = source.stem[:_MAX_STEM_CHARS]
        filename = f"{stem}~{self.name}-{digest[:_DIGEST_CHARS]}{suffix}"
        target_dir = self._resolve(self.out_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
        variant.save(target_dir / filename, **save_args)
        if self.out_dir.is_absolute():
            return str(self.out_dir / filename)
        return (self.out_dir / filename).as_posix()

    def _transform(
        self, image: ModuleType, img: Any, rng: random.Random
    ) -> tuple[Any, str, dict[str, Any], str]:
        """``(new image, file suffix, save kwargs, label of the parameters used)``."""
        raise NotImplementedError


class ImageRotate(ImageOperator):
    """Rotates by 1.5 to 6 degrees either way, expanding the canvas with white."""

    name = "image_rotate"

    def _transform(
        self, image: ModuleType, img: Any, rng: random.Random
    ) -> tuple[Any, str, dict[str, Any], str]:
        angle = round(rng.choice((-1, 1)) * rng.uniform(MIN_ANGLE, MAX_ANGLE), 1)
        rgb = img.convert("RGB")
        rotated = rgb.rotate(
            angle, resample=image.Resampling.BICUBIC, expand=True, fillcolor=_WHITE
        )
        return rotated, ".png", {"format": "PNG"}, f"angle={angle}"


class ImageCompress(ImageOperator):
    """Re-saves as a JPEG at quality 10 to 30: blocky, like a forwarded phone photo."""

    name = "image_compress"

    def _transform(
        self, image: ModuleType, img: Any, rng: random.Random
    ) -> tuple[Any, str, dict[str, Any], str]:
        quality = rng.randint(MIN_QUALITY, MAX_QUALITY)
        return img.convert("RGB"), ".jpg", {"format": "JPEG", "quality": quality}, f"q={quality}"
