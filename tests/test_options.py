"""Unit tests for core/options.py. Run: pytest"""

from pathlib import Path

import pytest

from core.options import (OptionError, format_language_table, resolve_format,
                          resolve_language)

SUPPORTED = ["md", "txt", "tex"]
CODES = {"en": "English", "it": "Italian", "en_GB": "British English"}


def test_format_from_option_wins_over_extension():
    assert resolve_format(Path("notes.txt"), "md", SUPPORTED, "md") == "md"
    assert resolve_format(Path("notes.txt"), ".TEX", SUPPORTED, "md") == "tex"


def test_format_from_extension():
    assert resolve_format(Path("thesis.MD"), None, SUPPORTED, "txt") == "md"


def test_fallback_only_without_a_file():
    assert resolve_format(None, None, SUPPORTED, "md") == "md"


def test_unsupported_format_is_an_error():
    with pytest.raises(OptionError, match="docx"):
        resolve_format(Path("thesis.docx"), None, SUPPORTED, "md")
    with pytest.raises(OptionError):
        resolve_format(Path("README"), None, SUPPORTED, "md")     # no extension
    with pytest.raises(OptionError):
        resolve_format(Path("a.md"), "rst", SUPPORTED, "md")


def test_language_resolution():
    assert resolve_language(None, "English", CODES) == ("English", None)
    assert resolve_language("it", "English", CODES) == ("Italian", None)
    assert resolve_language("british english", "English", CODES) == ("british english", None)
    name, warning = resolve_language("Klingon", "English", CODES)
    assert name == "Klingon" and "not a known" in warning


def test_language_table_lists_every_code():
    table = format_language_table(CODES)
    assert all(code in table and name in table for code, name in CODES.items())
