"""Image perturbations stay inside the suite directory and refuse oversized files."""

from __future__ import annotations

import builtins
import io
import os
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kasauti.models import Case
from kasauti.packs.extraction import perturbations
from kasauti.packs.extraction.perturbations import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_PIXELS,
    ImageCompress,
    ImageReadError,
    ImageRotate,
)


def _make_image(path: Path, size: tuple[int, int] = (40, 30)) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 30, 30)).save(path)


@pytest.fixture
def suite(tmp_path: Path) -> Path:
    root = tmp_path / "suite"
    root.mkdir()
    return root


def _symlink_or_skip(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("this machine cannot create symbolic links")


def _refused(op: ImageRotate | ImageCompress, case: Case, field: str) -> str:
    with pytest.raises(ImageReadError, match=field) as info:
        op.apply(case, random.Random(0))
    return str(info.value)


def test_caps_are_documented_constants() -> None:
    assert MAX_IMAGE_BYTES == 50 * 1024 * 1024
    assert MAX_IMAGE_PIXELS == 40_000_000
    doc = perturbations.__doc__ or ""
    assert "MAX_IMAGE_BYTES" in doc
    assert "MAX_IMAGE_PIXELS" in doc


def test_absolute_source_outside_base_dir_is_refused(suite: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret-outside.png"
    _make_image(outside)
    op = ImageRotate(out_dir=Path("v"), base_dir=suite)
    message = _refused(op, Case(id="c1", input={"scan": str(outside)}), "'scan'")
    assert "secret-outside" not in message
    assert str(tmp_path) not in message
    assert not (suite / "v").exists()


def test_dotdot_source_is_refused(suite: Path, tmp_path: Path) -> None:
    _make_image(tmp_path / "secret-up.png")
    op = ImageCompress(out_dir=Path("v"), base_dir=suite)
    message = _refused(op, Case(id="c1", input={"pages": ["../secret-up.png"]}), r"pages\.0")
    assert "secret-up" not in message


def test_symlinked_source_pointing_outside_is_refused(suite: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret-target.png"
    _make_image(outside)
    _symlink_or_skip(suite / "inside.png", outside)
    op = ImageRotate(out_dir=Path("v"), base_dir=suite)
    message = _refused(op, Case(id="c1", input={"image": "inside.png"}), "'image'")
    assert "secret-target" not in message


def test_output_dir_outside_base_dir_is_refused(suite: Path, tmp_path: Path) -> None:
    _make_image(suite / "a.png")
    op = ImageRotate(out_dir=tmp_path / "secret-out", base_dir=suite)
    message = _refused(op, Case(id="c1", input={"image": "a.png"}), "'image'")
    assert "secret-out" not in message
    assert not (tmp_path / "secret-out").exists()


def test_output_dir_through_a_symlink_outside_is_refused(suite: Path, tmp_path: Path) -> None:
    _make_image(suite / "a.png")
    elsewhere = tmp_path / "secret-elsewhere"
    elsewhere.mkdir()
    _symlink_or_skip(suite / "variants", elsewhere)
    op = ImageRotate(out_dir=Path("variants") / "images", base_dir=suite)
    message = _refused(op, Case(id="c1", input={"image": "a.png"}), "'image'")
    assert "secret-elsewhere" not in message
    assert list(elsewhere.iterdir()) == []


def test_relative_paths_inside_base_dir_still_work(suite: Path) -> None:
    _make_image(suite / "imgs" / "a.png")
    op = ImageCompress(out_dir=Path("v"), base_dir=suite)
    derived = op.apply(Case(id="c1", input={"image": "imgs/a.png"}), random.Random(0))
    assert derived is not None
    assert (suite / derived.input["image"]).is_file()


def test_file_over_the_byte_cap_is_refused_before_reading(
    suite: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_image(suite / "secret-big.png")
    monkeypatch.setattr(perturbations, "MAX_IMAGE_BYTES", 10)
    monkeypatch.setattr(Path, "open", _forbidden)
    op = ImageRotate(out_dir=Path("v"), base_dir=suite)
    message = _refused(op, Case(id="c1", input={"image": "secret-big.png"}), "'image'")
    assert "byte" in message
    assert "secret-big" not in message


def _forbidden(self: Path, *args: object, **kwargs: object) -> None:
    raise AssertionError("an oversized file was opened")


def test_file_that_grew_past_the_cap_after_stat_is_refused(
    suite: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = suite / "secret-grew.png"
    _make_image(source)
    monkeypatch.setattr(perturbations, "MAX_IMAGE_BYTES", 10)
    op = ImageRotate(out_dir=Path("v"), base_dir=suite)
    with pytest.raises(ImageReadError, match="byte limit") as info:
        op._read_capped(source, "image")
    assert "secret-grew" not in str(info.value)


@pytest.mark.parametrize(
    ("method", "error"),
    [
        ("resolve", RuntimeError("Symlink loop from 'secret-loop'")),
        ("stat", PermissionError(13, "Permission denied", "secret-loop")),
    ],
)
def test_os_errors_name_the_field_not_the_path(
    suite: Path, monkeypatch: pytest.MonkeyPatch, method: str, error: Exception
) -> None:
    _make_image(suite / "a.png")
    op = ImageRotate(out_dir=Path("v"), base_dir=suite)
    real = getattr(Path, method)

    def failing(self: Path, *args: object, **kwargs: object) -> object:
        if self.name == "a.png":
            raise error
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, method, failing)
    message = _refused(op, Case(id="c1", input={"image": "a.png"}), "'image'")
    assert type(error).__name__ in message
    assert "secret-loop" not in message


def test_a_refused_later_image_leaves_no_variant_behind(
    suite: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_image(suite / "small.png", size=(10, 10))
    _make_image(suite / "wide.png", size=(100, 100))
    monkeypatch.setattr(perturbations, "MAX_IMAGE_PIXELS", 1_000)
    op = ImageCompress(out_dir=Path("v"), base_dir=suite)
    case = Case(id="c1", input={"pages": ["small.png", "wide.png"]})
    _refused(op, case, r"pages\.1")
    assert not (suite / "v").exists()


def test_image_over_the_pixel_cap_is_refused(suite: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _make_image(suite / "secret-wide.png", size=(100, 100))
    monkeypatch.setattr(perturbations, "MAX_IMAGE_PIXELS", 1_000)
    op = ImageCompress(out_dir=Path("v"), base_dir=suite)
    message = _refused(op, Case(id="c1", input={"image": "secret-wide.png"}), "'image'")
    assert "pixel" in message
    assert "secret-wide" not in message
    assert not (suite / "v").exists()


def _counting_open(real: Callable[..., Any], source: Path, seen: list[str]) -> Callable[..., Any]:
    def wrapper(file: object, *args: object, **kwargs: object) -> Any:
        if isinstance(file, str | os.PathLike) and os.fspath(file) == os.fspath(source):
            seen.append(os.fspath(file))
        return real(file, *args, **kwargs)

    return wrapper


def test_source_image_is_read_from_disk_once(suite: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = suite / "a.png"
    _make_image(source)
    seen: list[str] = []
    monkeypatch.setattr(builtins, "open", _counting_open(builtins.open, source.resolve(), seen))
    monkeypatch.setattr(io, "open", _counting_open(io.open, source.resolve(), seen))
    op = ImageRotate(out_dir=Path("v"), base_dir=suite)
    assert op.apply(Case(id="c1", input={"image": "a.png"}), random.Random(0)) is not None
    assert len(seen) == 1
