"""Hard lines (D-66): numbering, positions <-> lines. Run: pytest"""

import shutil
import subprocess

import pytest

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from core.lines import LineIndex
from llm.schema import AnalysisResult, Suggestion

TEXT = "one\ntwo two\n\nfour"
SAMPLE = open("samples/long_sample.md", encoding="utf-8").read()


def test_lines_are_numbered_from_one():
    lines = LineIndex(TEXT)
    assert lines.count == 4
    assert [lines.text_of(n) for n in range(1, 5)] == ["one", "two two", "", "four"]


def test_position_to_line_at_the_borders():
    lines = LineIndex(TEXT)
    assert lines.line_of(0) == 1
    assert lines.line_of(3) == 1            # the newline belongs to the line it ends
    assert lines.line_of(4) == 2            # first character of the next line
    assert lines.line_of(12) == 3           # an empty line has its own newline
    assert lines.line_of(len(TEXT)) == 4    # end of the text: last line
    for outside in (-1, len(TEXT) + 1):
        with pytest.raises(ValueError):
            lines.line_of(outside)


def test_a_final_newline_does_not_add_a_line():
    lines = LineIndex("one\ntwo\n")
    assert lines.count == 2
    assert lines.line_of(8) == 2            # after the final newline: still the last line
    assert (lines.start_of(2), lines.end_of(2)) == (4, 7)
    assert LineIndex("one\n\n").count == 2  # ...but an empty last line counts


def test_empty_text_has_one_empty_line():
    lines = LineIndex("")
    assert (lines.count, lines.line_of(0), lines.text_of(1)) == (1, 1, "")
    assert LineIndex("\n").count == 1


def test_only_newlines_end_a_line():
    """str.splitlines would also cut at these characters; an editor does not."""
    assert LineIndex("a\x0cb\u2028c\x85d\ne").count == 2


def test_unknown_lines_are_refused():
    lines = LineIndex(TEXT)
    for line in (0, 5):
        with pytest.raises(ValueError):
            lines.start_of(line)


def test_lines_of_a_span():
    lines = LineIndex(TEXT)
    assert lines.lines_of(4, 7) == (2, 2)
    assert lines.lines_of(4, 12) == (2, 2)  # end excluded: the newline of line 2 is its last
    assert lines.lines_of(1, 14) == (1, 4)
    assert lines.lines_of(4, 4) == (2, 2)   # insertion point
    with pytest.raises(ValueError):
        lines.lines_of(5, 4)


def test_every_position_of_a_real_text():
    """Round trip on the whole sample: each position is inside the line it belongs to."""
    lines = LineIndex(SAMPLE)
    for position in range(len(SAMPLE)):
        line = lines.line_of(position)
        assert lines.start_of(line) <= position <= lines.end_of(line)
        assert line == SAMPLE.count("\n", 0, position) + 1


def test_numbers_match_an_external_tool(tmp_path):
    """The reference is what other programs print (grep -n), not our own code."""
    if shutil.which("grep") is None:
        pytest.skip("grep not installed")
    path = tmp_path / "sample.md"
    path.write_text(SAMPLE, encoding="utf-8")
    out = subprocess.run(["grep", "-n", "comparision", path], capture_output=True, text=True)
    number, content = out.stdout.rstrip("\n").split(":", 1)
    lines = LineIndex(SAMPLE)
    assert lines.line_of(SAMPLE.index("comparision")) == int(number)
    assert lines.text_of(int(number)) == content


# --- units and suggestions carry their lines ------------------------------------
def make_document(source, *pairs):
    """Chunks of one paragraph; suggestions (original, replacement) in the first."""
    document = Document(source, chunk_document(source, 1, 200))
    found = [Suggestion(original=o, replacement=r, category="grammar", severity="error",
                        explanation="test") for o, r in pairs]
    document.set_analysis(0, AnalysisResult(has_errors=bool(found), suggestions=found),
                          anchor_suggestions(document.chunks[0].chunk.text, found), "")
    return document


def test_a_chunk_carries_the_line_numbers_of_the_document():
    document = make_document("# Title\n\nfirst line\nsecond line\n\nother\n")
    assert document.chunk_lines(1) == (3, 4)
    chunk = document.chunks[1].chunk
    assert document.lines.numbered(chunk.start, chunk.end) == [(3, "first line"),
                                                              (4, "second line")]
    assert document.chunk_lines(2) == (6, 6)


def test_a_cut_line_keeps_its_number():
    """A paragraph longer than the maximum is split inside a line."""
    document = make_document("Title\n\nOne two three. Four five six.\n")
    assert document.lines.numbered(22, 36) == [(3, "Four five six.")]


def test_a_suggestion_is_on_the_line_of_the_words_that_change():
    """The model quotes two lines, but only a word of the second one changes."""
    document = make_document("The first line and\nthe results shows it.\n",
                             ("line and\nthe results shows", "line and\nthe results show"))
    sid = document.chunks[0].suggestion_ids[0]
    assert document.suggestion_lines(sid) == (2, 2)


def test_a_suggestion_not_found_has_no_line():
    document = make_document("Some text.\n", ("completely different words", "x"))
    assert document.suggestion_lines(document.chunks[0].suggestion_ids[0]) is None


def test_show_chunks_sees_the_text_the_app_sees(tmp_path, monkeypatch, capsys):
    """D-87: a byte order mark is not in the first chunk and does not move the others."""
    from scripts import show_chunks

    def shown(mark):
        path = tmp_path / "a.md"
        path.write_text(mark + "# One\n\nSome text.\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["show_chunks", str(path)])
        show_chunks.main()
        return capsys.readouterr().out
    assert "\ufeff" not in shown("\ufeff") and shown("\ufeff") == shown("")


def test_show_chunks_uses_the_format_of_the_file(tmp_path, monkeypatch, capsys):
    """D-90: from the extension, or --format."""
    from scripts import show_chunks

    def shown(name, *options):
        path = tmp_path / name
        path.write_text("One.\n\n\\[ x \\]\n", encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["show_chunks", str(path), *options])
        return show_chunks.main(), capsys.readouterr().out
    assert "chunk 1 | code" in shown("a.tex")[1] and "code" not in shown("a.md")[1]
    assert "chunk 1 | code" in shown("a.md", "--format", "tex")[1]
    code, out = shown("a.docx")
    assert code == 1 and out.startswith("Error: unsupported format")
