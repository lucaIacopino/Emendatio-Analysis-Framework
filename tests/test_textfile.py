"""D-84, D-87: line ending and byte order mark of the file are recognised, hidden from the
app, used again."""

import pytest

from core.textfile import BOM, EncodingError, FileStyle, line_ending, read_text_file, write_text_file


@pytest.mark.parametrize("raw, ending", [
    ("one\ntwo\n", "\n"),
    ("one\r\ntwo\r\n", "\r\n"),
    ("one\r\ntwo", "\r\n"),               # no ending on the last line
    ("one line", "\n"), ("", "\n"),
    ("a\r\nb\r\nc\n", "\r\n"),           # mixed: the most used
    ("a\nb\nc\r\n", "\n"),
    ("a\r\nb\n", "\n"),                   # as many: the one of Linux
])
def test_line_ending(raw, ending):
    assert line_ending(raw) == ending


@pytest.mark.parametrize("raw", [
    b"", b"one", b"one\ntwo\n", b"one\n\n\ntwo", b"one\r\ntwo\r\n", b"\r\n\r\none\r\n",
    "perch\u00e9\r\n\u4f60\u597d\r\n".encode(), b"a trailing space \r\n\tand a tab\r\n"])
def test_a_file_with_one_ending_comes_back_byte_by_byte(tmp_path, raw):
    path, copy = tmp_path / "a.md", tmp_path / "b.md"
    for mark in (b"", BOM.encode()):
        path.write_bytes(mark + raw)
        text, style = read_text_file(path)
        assert "\r" not in text and BOM not in text and style.bom is bool(mark)
        write_text_file(copy, text, style)
        assert copy.read_bytes() == mark + raw


def test_only_the_mark_at_the_start_is_taken_away(tmp_path):
    path, copy = tmp_path / "a.md", tmp_path / "b.md"
    raw = (BOM + BOM + "one" + BOM + "\n").encode()
    path.write_bytes(raw)
    text, style = read_text_file(path)
    assert text == BOM + "one" + BOM + "\n" and style == FileStyle("\n", True)
    write_text_file(copy, text, style)
    assert copy.read_bytes() == raw


def test_a_new_file_has_no_mark(tmp_path):
    write_text_file(tmp_path / "a.md", "one\n")
    assert (tmp_path / "a.md").read_bytes() == b"one\n"


def test_the_text_is_the_one_read_before(tmp_path):
    """Same text as Path.read_text, also for mixed files and the lone \\r of old Macs."""
    path = tmp_path / "a.md"
    for raw in (b"a\r\nb\nc\rd", b"a\r\r\nb\n\rc", b"\r", b"one\xef\xbb\xbftwo\r\n"):
        path.write_bytes(raw)
        assert read_text_file(path)[0] == path.read_text(encoding="utf-8")


NOT_UTF8 = {                                    # how the Windows Notepad calls them
    "ANSI": "perch\u00e9\n".encode("cp1252"),
    "Unicode": "perch\u00e9\n".encode("utf-16"),
}


@pytest.mark.parametrize("encoding", NOT_UTF8)
def test_a_file_that_is_not_utf8(tmp_path, encoding):
    """D-89: the message names the file, the line and what to do; nothing is guessed."""
    path = tmp_path / "tesi.md"
    path.write_bytes("citt\u00e0\nsecond line\n".encode() + NOT_UTF8[encoding])
    with pytest.raises(EncodingError) as error:
        read_text_file(path)
    assert f"'{path}' is not saved in UTF-8 (first wrong character at line 3)" in str(error.value)
    assert "save it with the encoding UTF-8" in str(error.value)
