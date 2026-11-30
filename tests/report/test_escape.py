"""Unit tests for escaping suite text and formatting numbers."""

from __future__ import annotations

import math

import pytest

from kasauti.report import numbers
from kasauti.report.escape import ELLIPSIS, escape_text, marker_token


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


def test_number_formatting() -> None:
    assert numbers.value(None) == "n/a"
    assert numbers.value(math.nan) == "n/a"
    assert numbers.value(12345.6) == "12,346"
    assert numbers.signed(0.0) == "0.000"
    assert numbers.signed(0.0001) == "0.000"
    assert numbers.signed(0.25) == "+0.250"
    assert numbers.signed(math.inf) == "n/a"
    assert numbers.percent(None) == "n/a"
    assert numbers.percent(0.5) == "50.0%"
