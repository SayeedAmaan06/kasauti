from __future__ import annotations

from decimal import Decimal

import pytest

from kasauti.checks.text import normalize_text, to_decimal, values_equal


def test_nfkc_casefold_and_whitespace_collapse() -> None:
    fullwidth_foo = "".join(map(chr, (0xFF26, 0xFF4F, 0xFF4F)))
    assert normalize_text(f"  {fullwidth_foo}{chr(0xA0)}  BAR\n\tbaz ") == "foo bar baz"
    assert normalize_text("Straße") == normalize_text("STRASSE")


def test_devanagari_nukta_forms_compare_equal() -> None:
    precomposed = "क़ान"  # क़ान with U+0958
    decomposed = "क़ान"  # क + nukta + ा + न
    assert normalize_text(precomposed) == normalize_text(decomposed)
    assert values_equal(precomposed, decomposed)


def test_kannada_vowel_sign_forms_compare_equal() -> None:
    precomposed = "ಕೀ  ರಾಜ"  # ಕೀ ರಾಜ, extra space
    decomposed = "ಕೀ ರಾಜ"  # ಕ + ಿ + ೕ
    assert normalize_text(precomposed) == normalize_text(decomposed)


def test_different_indic_text_stays_different() -> None:
    assert not values_equal("ಕೀ", "ಕಿ")
    assert not values_equal("का", "खा")


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        (6, 6.0, True),
        (6, 7, False),
        ("0.1", 0.1, False),
        (True, 1, False),
        (None, None, True),
        ({"a": " X "}, {"a": "x"}, True),
        ({"a": 1}, {"a": 1, "b": 2}, False),
        (["A", 1], ["a", 1], True),
        (["A"], ["a", "b"], False),
        (0.1 + 0.2, 0.3, False),
        (float("nan"), float("nan"), False),
        (float("nan"), float("inf"), False),
        (float("inf"), float("inf"), False),
    ],
)
def test_values_equal(a: object, b: object, same: bool) -> None:
    assert values_equal(a, b) is same


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1,234.50", Decimal("1234.50")),
        ("12,34,567", Decimal(1234567)),
        (" -7 ", Decimal(-7)),
        ("1,5", None),
        ("1_000", None),
        ("1e3", None),
        ("NaN", None),
        ("", None),
    ],
)
def test_to_decimal_strings(text: str, value: Decimal | None) -> None:
    assert to_decimal(text) == value


def test_to_decimal_other_types() -> None:
    assert to_decimal(Decimal("2.5")) == Decimal("2.5")
    assert to_decimal(Decimal("Infinity")) is None
    assert to_decimal(None) is None
    assert to_decimal(True) is None
