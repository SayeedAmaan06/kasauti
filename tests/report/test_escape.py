"""Unit tests for escaping suite text and formatting numbers."""

from __future__ import annotations

import math

import pytest

from kasauti.report import numbers
from kasauti.report.escape import ELLIPSIS, escape_text, marker_token, plain_text


def test_long_text_is_cut_with_an_ellipsis() -> None:
    out = escape_text("a" * 500, max_len=20)
    assert out == "a" * 19 + ELLIPSIS


def test_newlines_and_bidi_overrides_become_spaces() -> None:
    assert escape_text("a\nb\r\nc\N{RIGHT-TO-LEFT OVERRIDE}d") == "a b c d"


def test_c1_controls_marks_and_lone_surrogates_are_removed() -> None:
    raw = "a" + chr(0x85) + "b" + chr(0x200F) + "c" + chr(0xD800) + "d"
    out = escape_text(raw)
    assert out == "a b c d"
    out.encode("utf-8")


@pytest.mark.parametrize(
    ("raw", "forbidden"),
    [
        ("@team", "@team"),
        ("me@example.com", "@example"),
        ("see www.evil.example", "www.evil"),
        ("<img src=x>", "<img"),
        ("&lt;", "&lt;"),
        ("`code`", "`code`"),
        ("$x$", "$x$"),
    ],
)
def test_escape_removes_active_syntax(raw: str, forbidden: str) -> None:
    assert forbidden not in escape_text(raw)


def test_marker_token_keeps_only_safe_characters() -> None:
    assert marker_token("my suite/<x>") == "my_suite__x_"
    assert marker_token("") == "_"


def test_invisible_characters_are_stripped() -> None:
    raw = "t\u00ad0\u200b0\u200c1\u200d~\u2060x\ufeffy" + chr(0xE0041) + chr(0xE007F) + "z"
    assert escape_text(raw) == "t001\\~xyz"


@pytest.mark.parametrize(
    "char",
    [
        0x034F,
        0x115F,
        0x17B4,
        0x2065,
        0x206A,
        0x2800,
        0x3164,
        0xFE0F,
        0xFFA0,
        0xFFF9,
        0x1D173,
        0xE0100,
    ],
)
def test_blank_looking_fillers_are_stripped(char: int) -> None:
    assert escape_text(f"a{chr(char)}b") == "ab"


def test_zero_width_space_inserted_after_mentions_stays() -> None:
    out = escape_text("@team \u200b#12")
    assert out == "@\u200bteam \\#\u200b12"


def test_plain_text_strips_controls_and_invisibles_but_keeps_markdown() -> None:
    raw = "a\x1b[31mred\u200b*b*\u202e\n"
    assert plain_text(raw) == "a [31mred*b*"


def test_number_formatting() -> None:
    assert numbers.value(None) == "n/a"
    assert numbers.value(math.nan) == "n/a"
    assert numbers.value(12345.6) == "12,346"
    assert numbers.signed(0.0) == "0.000"
    assert numbers.signed(0.25) == "+0.250"
    assert numbers.signed(math.inf) == "n/a"
    assert numbers.percent(None) == "n/a"
    assert numbers.percent(0.5) == "50.0%"


def test_small_numbers_keep_significant_digits() -> None:
    assert numbers.value(0.0001) == "0.000100"
    assert numbers.value(0.000123456) == "0.000123"
    assert numbers.value(0.0123) == "0.012"
    assert numbers.signed(0.0001) == "+0.000100"
    assert numbers.signed(-0.00002) == "-0.0000200"
    assert numbers.value(1e-20) == "1.00e-20"


def test_cost_and_latency_carry_units() -> None:
    assert numbers.value(0.0001, "cost_usd") == "$0.000100"
    assert numbers.signed(-0.00002, "cost_usd") == "-$0.0000200"
    assert numbers.signed(0.00002, "cost_usd") == "+$0.0000200"
    assert numbers.value(12.0, "latency_ms") == "12.0 ms"
    assert numbers.signed(1500.0, "latency_ms") == "+1,500 ms"
    assert numbers.value(0.5, "answer") == "0.500"


def test_interval_marks_an_unbounded_side() -> None:
    assert numbers.interval(None, 0.1) == "[unbounded, 0.100]"
    assert numbers.interval(-0.1, None) == "[-0.100, unbounded]"
    assert numbers.interval(0.0001, 0.0002, "cost_usd") == "[$0.000100, $0.000200]"
