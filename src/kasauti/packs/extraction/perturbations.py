"""Image perturbations for document extraction: a slight rotation and heavy JPEG compression.

They act on every string in ``Case.input`` that names an image file (by suffix),
write a variant image into ``out_dir`` and point the derived case at it. Relative
input paths resolve against ``base_dir`` (default: the working directory), and a
relative ``out_dir`` keeps the new path relative too, matching the rule that paths
are relative to the directory holding ``kasauti.yaml``.

Guards, since a case file can name any path:

- the resolved source image and the resolved ``out_dir`` must both lie under
  ``base_dir`` (symbolic links are followed before the check), so ``..``, an
  absolute path elsewhere or a linked directory cannot read or write outside it;
- a source larger than ``MAX_IMAGE_BYTES`` (50 MiB) is refused before it is read;
- an image whose header declares more than ``MAX_IMAGE_PIXELS`` (40 million) pixels
  is refused before it is decoded: a decompression-bomb guard, stricter than
  Pillow's own.

Every refusal names the input field, never the path.

Pillow is imported only when an operator runs: install ``kasauti[image]``.
"""

from __future__ import annotations

import copy
import hashlib
import io
import random
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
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
# Larger than any scanned page; refused before the file is read.
MAX_IMAGE_BYTES = 50 * 1024 * 1024
# About a 600 dpi A3 scan; refused before the pixels are decoded.
MAX_IMAGE_PIXELS = 40_000_000
_OUTSIDE_OUT_DIR = "has its variant directory outside the suite directory"

PILLOW_MISSING = (
    "image perturbations need Pillow, which is not installed; "
    "install it with: pip install 'kasauti[image]'"
)


class ImageSupportMissing(ImportError):
    """Pillow is not installed. The message says to install ``kasauti[image]``."""


class ImageReadError(ValueError):
    """An image named in a case could not be read or its variant written."""


class ImageRefused(ImageReadError):
    """An image or variant path lies outside ``base_dir``, or the image is too large."""


class _ImageNotFound(FileNotFoundError):
    """A named image is missing. Raised with a message that names only the field."""


@dataclass(frozen=True)
class _Rendered:
    """A transformed image waiting to be saved under ``filename``."""

    image: Any
    filename: str
    save_args: dict[str, Any]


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

    def _base(self) -> Path:
        return (self.base_dir or Path.cwd()).resolve()

    def _refuse(self, field: str, reason: str) -> ImageRefused:
        return ImageRefused(f"{self.name}: image at input field {field!r} {reason}")

    def _source(self, base: Path, raw: str, field: str) -> Path:
        """The resolved source image, checked to lie under ``base`` and fit the byte cap."""
        candidate = Path(raw)
        resolved = (candidate if candidate.is_absolute() else base / candidate).resolve()
        if not resolved.is_relative_to(base):
            raise self._refuse(field, "lies outside the suite directory")
        if not resolved.is_file():
            raise _ImageNotFound(f"{self.name}: image at input field {field!r} not found")
        if resolved.stat().st_size > MAX_IMAGE_BYTES:
            raise self._refuse(field, f"is over the {MAX_IMAGE_BYTES} byte limit")
        return resolved

    def _target_dir(self, base: Path, field: str) -> Path:
        """Where variants go, checked (links followed) to lie under ``base``. Not created."""
        target = self.out_dir if self.out_dir.is_absolute() else base / self.out_dir
        if not target.resolve().is_relative_to(base):
            raise self._refuse(field, _OUTSIDE_OUT_DIR)
        return target

    def apply(self, case: Case, rng: random.Random) -> Case | None:
        """The case pointed at variant images, or ``None`` when no input names an image.

        A named image that is missing, unreadable, too large or outside ``base_dir``
        raises (``FileNotFoundError`` or :class:`ImageReadError`) rather than being
        skipped: a silent skip would hide a broken suite. Messages name the input
        field, never the path.
        """
        paths = _image_paths(case.input)
        if not paths:
            return None
        image = load_pil()
        fields = [_field_label(path) for path in paths]
        with self._errors_named(image, fields[0]):
            base = self._base()
            target_dir = self._target_dir(base, fields[0])
        # Every image is read, checked and transformed before any variant is written,
        # so a refusal of a later image leaves no partial output behind.
        rendered: list[_Rendered] = []
        for path, field in zip(paths, fields, strict=True):
            with self._errors_named(image, field):
                raw = str(_read(case.input, path))
                rendered.append(self._render(image, self._source(base, raw, field), field, rng))
        new_input: Any = case.input
        for path, field, done in zip(paths, fields, rendered, strict=True):
            with self._errors_named(image, field):
                variant = self._save(done, base, target_dir, field)
            new_input = replace_at(new_input, path, _constant(variant))
        return case.model_copy(update={"input": new_input})

    @contextmanager
    def _errors_named(self, image: ModuleType, field: str) -> Iterator[None]:
        """Turns OS and Pillow errors into :class:`ImageReadError` naming only ``field``.

        Their own messages quote file paths (a symlink loop, a permission error, a
        decoder failure), so only the exception type is kept.
        """
        try:
            yield
        except (ImageReadError, _ImageNotFound):
            raise
        except (OSError, RuntimeError, ValueError, image.DecompressionBombError) as exc:
            raise ImageReadError(
                f"{self.name}: image at input field {field!r} could not be "
                f"read or written: {type(exc).__name__}"
            ) from None

    def _read_capped(self, source: Path, field: str) -> bytes:
        """The file's bytes, refusing more than ``MAX_IMAGE_BYTES`` even if it grew."""
        with source.open("rb") as handle:
            data = handle.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise self._refuse(field, f"is over the {MAX_IMAGE_BYTES} byte limit")
        return data

    def _render(self, image: ModuleType, source: Path, field: str, rng: random.Random) -> _Rendered:
        # Read once: the same bytes feed the decoder and the file-name digest.
        data = self._read_capped(source, field)
        with image.open(io.BytesIO(data)) as opened:
            width, height = opened.size
            if width * height > MAX_IMAGE_PIXELS:
                raise self._refuse(field, f"is over the {MAX_IMAGE_PIXELS} pixel limit")
            img = _upright(opened)
            variant, suffix, save_args, label = self._transform(image, img, rng)
        digest = hashlib.sha256(data + label.encode("utf-8")).hexdigest()
        stem = source.stem[:_MAX_STEM_CHARS]
        filename = f"{stem}~{self.name}-{digest[:_DIGEST_CHARS]}{suffix}"
        return _Rendered(variant, filename, save_args)

    def _save(self, done: _Rendered, base: Path, target_dir: Path, field: str) -> str:
        target_dir.mkdir(parents=True, exist_ok=True)
        destination = target_dir / done.filename
        # Checked again once created, in case a link appeared since the first check.
        # Best effort: a link swapped in after this point is outside these guards,
        # which are defence in depth, not a sandbox.
        if not target_dir.resolve().is_relative_to(base) or destination.is_symlink():
            raise self._refuse(field, _OUTSIDE_OUT_DIR)
        done.image.save(destination, **done.save_args)
        if self.out_dir.is_absolute():
            return str(self.out_dir / done.filename)
        return (self.out_dir / done.filename).as_posix()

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
