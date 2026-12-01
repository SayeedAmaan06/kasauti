"""The extraction pack: GSTIN and line-item checks, image perturbations and mutators."""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

import pytest

from kasauti.checks.registry import build_check
from kasauti.models import Case, CaseOutput, CheckSpec
from kasauti.packs.extraction.checks import gstin_check_char, gstin_problem, is_valid_gstin
from kasauti.packs.extraction.mutators import CorruptGstin, ShiftAmount
from kasauti.packs.extraction.pack import PACK
from kasauti.packs.extraction.perturbations import (
    ImageCompress,
    ImageReadError,
    ImageRotate,
    ImageSupportMissing,
    load_pil,
)

VECTORS = json.loads((Path(__file__).parent / "gstin_vectors.json").read_text(encoding="utf-8"))[
    "vectors"
]
VALID = "29ZZZZZ0000Z1ZM"


def _out(output: Any, case_id: str = "c1") -> CaseOutput:
    return CaseOutput(case_id=case_id, trial=0, output=output)


async def _score(spec: dict[str, Any], output: Any, case: Case | None = None) -> Any:
    check = build_check(CheckSpec.model_validate(spec), extra=PACK.checks())
    case = case or Case(id="c1", input={})
    assert check.applies(case)
    return await check.score(case, _out(output))


# ---- gstin_valid ------------------------------------------------------------


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: v["why"] + ":" + v["gstin"])
def test_gstin_agrees_with_vector_file(vector: dict[str, Any]) -> None:
    assert is_valid_gstin(vector["gstin"]) is vector["valid"]


def test_vector_file_has_both_outcomes() -> None:
    outcomes = [v["valid"] for v in VECTORS]
    assert outcomes.count(True) >= 5
    assert outcomes.count(False) >= 10


def test_check_char_matches_valid_vectors() -> None:
    for vector in VECTORS:
        if vector["valid"]:
            assert gstin_check_char(vector["gstin"][:14]) == vector["gstin"][14]


def test_gstin_problem_names_the_reason_without_the_value() -> None:
    assert gstin_problem(VALID) is None
    assert gstin_problem(123) == "GSTIN is not a string"
    assert gstin_problem("29ZZZZZ0000Z1Z") == "GSTIN does not have the 15-character format"
    assert gstin_problem("29ZZZZZ0000Z1ZN") == "GSTIN fails its checksum"


async def test_gstin_valid_passes_a_valid_gstin() -> None:
    result = await _score({"check": "gstin_valid", "field": "gstin"}, {"gstin": VALID})
    assert result.passed
    assert result.score == 1.0
    assert result.metric == "gstin_valid"


async def test_gstin_valid_fails_bad_checksum_without_quoting_it() -> None:
    bad = "29ZZZZZ0000Z1ZN"
    result = await _score({"check": "gstin_valid", "field": "gstin"}, {"gstin": bad})
    assert not result.passed
    assert result.error is None
    assert bad not in result.detail
    assert "checksum" in result.detail


async def test_gstin_valid_missing_field_scores_zero() -> None:
    result = await _score({"check": "gstin_valid", "field": "gstin"}, {})
    assert result.score == 0.0
    assert "missing" in result.detail


async def test_gstin_valid_null_fails_by_default_and_passes_with_allow_missing() -> None:
    spec: dict[str, Any] = {"check": "gstin_valid", "field": "gstin"}
    assert not (await _score(spec, {"gstin": None})).passed
    allowed = {**spec, "allow_missing": True}
    assert (await _score(allowed, {"gstin": None})).passed
    assert (await _score(allowed, {"gstin": ""})).passed
    assert not (await _score(allowed, {"gstin": "29ZZZZZ0000Z1ZN"})).passed


def test_gstin_valid_rejects_non_bool_allow_missing() -> None:
    with pytest.raises(ValueError, match="allow_missing"):
        build_check(
            CheckSpec(check="gstin_valid", params={"allow_missing": "yes"}), extra=PACK.checks()
        )


# ---- line_items_sum ---------------------------------------------------------


async def test_line_items_sum_passes_when_items_add_up() -> None:
    output = {"items": [{"amount": "1250.00"}, {"amount": 640.5}], "total": "1,890.50"}
    result = await _score({"check": "line_items_sum"}, output)
    assert result.passed


async def test_line_items_sum_fails_with_the_gap() -> None:
    output = {"items": [{"amount": "10"}, {"amount": "5"}], "total": "16"}
    result = await _score({"check": "line_items_sum"}, output)
    assert not result.passed
    assert "off by 1" in result.detail


async def test_line_items_sum_respects_tolerance_and_custom_keys() -> None:
    output = {"bill": {"lines": [{"value": "10.00"}], "grand": "10.01"}}
    spec = {
        "check": "line_items_sum",
        "field": "bill",
        "items": "lines",
        "amount": "value",
        "total": "grand",
        "tolerance": "0.01",
    }
    assert (await _score(spec, output)).passed


async def test_line_items_sum_missing_total_scores_zero() -> None:
    result = await _score({"check": "line_items_sum"}, {"items": []})
    assert result.score == 0.0
    assert "total" in result.detail


async def test_line_items_sum_non_number_amount_scores_zero() -> None:
    output = {"items": [{"amount": "ten"}], "total": "10"}
    result = await _score({"check": "line_items_sum"}, output)
    assert not result.passed
    assert "not a number" in result.detail


async def test_line_items_sum_items_not_a_list_scores_zero() -> None:
    result = await _score({"check": "line_items_sum"}, {"items": "x", "total": "1"})
    assert not result.passed


def test_line_items_sum_rejects_negative_tolerance() -> None:
    with pytest.raises(ValueError, match="tolerance"):
        build_check(
            CheckSpec(check="line_items_sum", params={"tolerance": -1}), extra=PACK.checks()
        )


# ---- mutators ---------------------------------------------------------------


def test_corrupt_gstin_breaks_the_checksum_only() -> None:
    out = _out({"seller": "Example Traders", "gstin": VALID, "total": "10"})
    mutated = CorruptGstin().apply(out, random.Random(1))
    new = mutated.output["gstin"]
    assert new != VALID
    assert new[:14] == VALID[:14]
    assert not is_valid_gstin(new)
    assert out.output["gstin"] == VALID  # the original is untouched


def test_corrupt_gstin_on_plain_string_output() -> None:
    mutated = CorruptGstin().apply(_out(VALID), random.Random(2))
    assert isinstance(mutated.output, str)
    assert not is_valid_gstin(mutated.output)


def test_corrupt_gstin_without_gstin_returns_output_unchanged() -> None:
    out = _out({"total": "10", "already_bad": "29ZZZZZ0000Z1ZN"})
    assert CorruptGstin().apply(out, random.Random(0)) == out


def test_corrupt_gstin_is_seeded() -> None:
    out = _out({"a": VALID, "b": "07QWERT1234Y1Z2"})
    first = CorruptGstin().apply(out, random.Random(5))
    second = CorruptGstin().apply(out, random.Random(5))
    assert first == second


def test_shift_amount_changes_one_money_field() -> None:
    out = _out({"total": 100, "items": [{"amount": 40.5}], "count": 2})
    mutated = ShiftAmount().apply(out, random.Random(3))
    changed = [
        mutated.output["total"] != 100,
        mutated.output["items"][0]["amount"] != 40.5,
    ]
    assert changed.count(True) == 1
    assert mutated.output["count"] == 2


def test_shift_amount_shifts_numeric_strings_in_decimal() -> None:
    out = _out({"total": "1,890.50", "name": "Rice"})
    mutated = ShiftAmount().apply(out, random.Random(0))
    assert mutated.output["total"] in {"1891.50", "1900.50", "1990.50"}
    assert mutated.output["name"] == "Rice"


def test_shift_amount_without_money_returns_unchanged() -> None:
    out = _out({"count": 2, "flag": True})
    assert ShiftAmount().apply(out, random.Random(0)) == out


# ---- image perturbations ----------------------------------------------------


def _make_image(path: Path, size: tuple[int, int] = (40, 30)) -> None:
    from PIL import Image

    Image.new("RGB", size, (200, 30, 30)).save(path)


@pytest.mark.parametrize("op_cls", [ImageRotate, ImageCompress])
def test_image_operator_writes_a_variant_in_the_output_dir(
    op_cls: type[ImageRotate] | type[ImageCompress], tmp_path: Path
) -> None:
    source = tmp_path / "bill.png"
    _make_image(source)
    out_dir = tmp_path / "variants"
    op = op_cls(out_dir=out_dir, base_dir=tmp_path)
    case = Case(id="c1", input={"image": str(source), "note": "keep"})
    derived = op.apply(case, random.Random(7))
    assert derived is not None
    new_path = Path(derived.input["image"])
    assert new_path.parent == out_dir
    assert new_path.is_file()
    assert new_path != source
    assert derived.input["note"] == "keep"
    assert source.is_file()


def test_image_operator_is_deterministic(tmp_path: Path) -> None:
    source = tmp_path / "bill.png"
    _make_image(source)
    op = ImageRotate(out_dir=tmp_path / "v", base_dir=tmp_path)
    case = Case(id="c1", input={"image": str(source)})
    first = op.apply(case, random.Random(1))
    second = op.apply(case, random.Random(1))
    assert first == second
    assert first is not None
    assert Path(first.input["image"]).read_bytes() == Path(second.input["image"]).read_bytes()


def test_image_compress_writes_jpeg(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "bill.png"
    _make_image(source)
    derived = ImageCompress(out_dir=tmp_path / "v", base_dir=tmp_path).apply(
        Case(id="c1", input={"image": str(source)}), random.Random(0)
    )
    assert derived is not None
    with Image.open(derived.input["image"]) as img:
        assert img.format == "JPEG"


def test_image_rotate_changes_the_pixels(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "bill.png"
    _make_image(source)
    derived = ImageRotate(out_dir=tmp_path / "v", base_dir=tmp_path).apply(
        Case(id="c1", input={"image": str(source)}), random.Random(0)
    )
    assert derived is not None
    with Image.open(derived.input["image"]) as img:
        assert img.size != (40, 30)


def test_relative_paths_resolve_against_base_dir_and_stay_relative(tmp_path: Path) -> None:
    (tmp_path / "imgs").mkdir()
    _make_image(tmp_path / "imgs" / "a.jpg")
    op = ImageRotate(out_dir=Path("variants"), base_dir=tmp_path)
    case = Case(id="c1", input={"pages": ["imgs/a.jpg"]})
    derived = op.apply(case, random.Random(0))
    assert derived is not None
    new = derived.input["pages"][0]
    assert not Path(new).is_absolute()
    assert new.startswith("variants/")
    assert (tmp_path / new).is_file()


def test_image_operator_not_applicable_without_image_paths(tmp_path: Path) -> None:
    op = ImageRotate(out_dir=tmp_path)
    assert op.apply(Case(id="c1", input={"text": "a b c", "n": 3}), random.Random(0)) is None


def test_image_operator_missing_file_names_the_field_not_the_path(tmp_path: Path) -> None:
    op = ImageCompress(out_dir=tmp_path, base_dir=tmp_path)
    case = Case(id="c1", input={"scan": {"front": str(tmp_path / "secret-name.png")}})
    with pytest.raises(FileNotFoundError, match=r"scan\.front") as info:
        op.apply(case, random.Random(0))
    assert "secret-name" not in str(info.value)


def test_unreadable_image_names_the_field_not_the_path(tmp_path: Path) -> None:
    junk = tmp_path / "secret-name.png"
    junk.write_bytes(b"not an image")
    op = ImageRotate(out_dir=tmp_path / "v", base_dir=tmp_path)
    with pytest.raises(ImageReadError, match=r"field 'image'.*UnidentifiedImageError") as info:
        op.apply(Case(id="c1", input={"image": str(junk)}), random.Random(0))
    assert "secret-name" not in str(info.value)


def test_urls_and_data_uris_are_not_treated_as_files(tmp_path: Path) -> None:
    op = ImageRotate(out_dir=tmp_path)
    case = Case(
        id="c1",
        input={"url": "https://example.test/bill.png", "inline": "data:image/png;base64,AAA.png"},
    )
    assert op.apply(case, random.Random(0)) is None


def test_exif_orientation_is_applied_before_transforming(tmp_path: Path) -> None:
    from PIL import Image

    source = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways: viewers turn it 90 degrees
    Image.new("RGB", (60, 20), (10, 10, 10)).save(source, exif=exif)
    derived = ImageCompress(out_dir=tmp_path / "v", base_dir=tmp_path).apply(
        Case(id="c1", input={"image": str(source)}), random.Random(0)
    )
    assert derived is not None
    with Image.open(derived.input["image"]) as img:
        assert img.size == (20, 60)


def test_long_file_names_are_truncated(tmp_path: Path) -> None:
    source = tmp_path / ("x" * 120 + ".png")
    _make_image(source)
    derived = ImageCompress(out_dir=tmp_path / "v", base_dir=tmp_path).apply(
        Case(id="c1", input={"image": str(source)}), random.Random(0)
    )
    assert derived is not None
    assert len(Path(derived.input["image"]).name) < 80


def test_missing_pillow_raises_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)
    with pytest.raises(ImageSupportMissing, match=r"kasauti\[image\]"):
        load_pil()


def test_image_operator_without_pillow_raises_before_touching_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "bill.png"
    _make_image(source)
    monkeypatch.setitem(sys.modules, "PIL", None)
    op = ImageRotate(out_dir=tmp_path / "v", base_dir=tmp_path)
    with pytest.raises(ImageSupportMissing):
        op.apply(Case(id="c1", input={"image": str(source)}), random.Random(0))
    assert not (tmp_path / "v").exists()


# ---- the pack ---------------------------------------------------------------


def test_pack_exposes_checks_perturbations_mutators_and_template() -> None:
    assert set(PACK.checks()) == {"gstin_valid", "line_items_sum"}
    assert {"image_rotate", "image_compress"} <= set(PACK.perturbations())
    assert {"corrupt_gstin", "shift_amount"} <= set(PACK.mutators())
    for name, op in PACK.perturbations().items():
        assert op.name == name
    for name, mutator in PACK.mutators().items():
        assert mutator.name == name
    assert (PACK.template() / "kasauti.yaml").is_file()


def test_image_operator_with_root_resolves_against_the_config_directory(tmp_path: Path) -> None:
    from kasauti.packs.extraction.perturbations import ImageRotate

    original = ImageRotate()
    rooted = original.with_root(tmp_path)

    assert rooted.base_dir == tmp_path
    assert original.base_dir is None
    assert type(rooted) is ImageRotate
