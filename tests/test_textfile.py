"""D-84: the line ending of the file is recognised, hidden from the app, used again."""

import pytest

from core.textfile import line_ending, read_text_file, write_text_file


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
    path.write_bytes(raw)
    text, ending = read_text_file(path)
    assert "\r" not in text
    write_text_file(copy, text, ending)
    assert copy.read_bytes() == raw


def test_the_text_is_the_one_read_before(tmp_path):
    """Same text as Path.read_text, also for mixed files and the lone \\r of old Macs."""
    path = tmp_path / "a.md"
    for raw in (b"a\r\nb\nc\rd", b"a\r\r\nb\n\rc", b"\r", b"\xef\xbb\xbfone\r\n"):
        path.write_bytes(raw)
        assert read_text_file(path)[0] == path.read_text(encoding="utf-8")
