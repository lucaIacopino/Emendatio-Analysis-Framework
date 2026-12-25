"""Error summary (D-67, D-75): open errors by chapter and section, two presentations."""

import asyncio

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from core.structure import Structure
from llm.schema import AnalysisResult, Suggestion
from tests.ui_helpers import summary_text
from ui.app import EmendatioApp
from ui.summary import summary_rows

SOURCE = """A preface with eror1.

# Introduction

Some eror2 and eror3 here.

## Motivation

This eror4 is alone.

## Clean

No mistakes.

# Method

## Setup

An eror5.
"""


def make_document():
    document = Document(SOURCE, chunk_document(SOURCE, 1, 200))
    for item in document.chunks:
        found = [Suggestion(original=f"eror{n}", replacement=f"error{n}", category="spelling",
                            severity="error", explanation="x")
                 for n in range(1, 6) if f"eror{n}" in item.chunk.text]
        document.set_analysis(item.chunk.id, AnalysisResult(has_errors=bool(found),
                                                            suggestions=found),
                              anchor_suggestions(item.chunk.text, found), "")
    return document


def rows(document, doc_format="md"):
    return [(r.kind, r.text, r.line) for r in
            summary_rows(document, Structure(document.source, doc_format))]


ALL = [("error", "eror1", 1),
       ("chapter", "Introduction", None), ("error", "eror2", 5), ("error", "eror3", 5),
       ("section", "Motivation", None), ("error", "eror4", 9),
       ("chapter", "Method", None), ("section", "Setup", None), ("error", "eror5", 19)]


def test_errors_are_grouped_with_their_line():
    assert rows(make_document()) == ALL          # titles without errors ("Clean") left out


def test_only_open_errors():
    document = make_document()
    document.accept(0)
    document.reject(3)
    assert rows(document) == [row for row in ALL[1:] if row[1] not in ("Motivation", "eror4")]
    document.undo()
    document.revert(0)
    assert rows(document) == ALL


def test_without_headings_there_are_only_errors():
    assert rows(make_document(), "txt") == [row for row in ALL if row[0] == "error"]


def test_added_words_have_a_row_too():
    source = "We results.\n"
    document = Document(source, chunk_document(source, 1, 200))
    found = [Suggestion(original="We results", replacement="We show results",
                        category="grammar", severity="error", explanation="x")]
    document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                          anchor_suggestions(source.strip(), found), "")
    assert rows(document) == [("error", "+ show", 1)]


# --- in the app ---------------------------------------------------------------------
def run(test, **options):
    async def main():
        app = EmendatioApp(make_document(), "md", "t.md", "m", **options)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await test(app, pilot)
    asyncio.run(main())


def test_the_tree_is_indented_and_the_list_is_not():
    async def check(app, pilot):
        assert summary_text(app) == [
            "    L1   eror1", "Introduction", "    L5   eror2", "    L5   eror3",
            "  Motivation", "    L9   eror4", "Method", "  Setup", "    L19  eror5"]
        await pilot.press("t")
        listed = summary_text(app)
        assert listed[1].startswith("╌╌ Introduction ╌") and len(listed[1]) == 30
        assert [row for row in listed if not row.startswith("╌")] == [
            "L1   eror1", "L5   eror2", "L5   eror3", "Motivation", "L9   eror4", "Setup",
            "L19  eror5"]
        await pilot.press("T")                              # and back, Caps Lock too
        assert summary_text(app)[1] == "Introduction"
    run(check)


def test_it_starts_with_the_saved_presentation():
    async def check(app, pilot):
        assert summary_text(app)[1].startswith("╌╌")
    run(check, summary="list")


def test_title_counts_the_open_errors_and_follows_the_decisions():
    async def check(app, pilot):
        summary = app.query_one("#summary")
        assert "Error summary · 5 open" in str(summary.border_title)
        await pilot.press("n", "a")
        assert "4 open" in str(summary.border_title)
        assert "eror1" not in " ".join(summary_text(app))
        await pilot.press("u")
        assert "5 open" in str(summary.border_title)
        for _ in range(5):
            await pilot.press("i")
        assert summary_text(app) == [] and "0 open" in str(summary.border_title)
        assert "No open errors" in summary.render_line(0).text
    run(check)


def test_the_current_error_is_highlighted():
    async def check(app, pilot):
        summary = app.query_one("#summary")
        await pilot.press("n", "n")
        assert summary.rows[summary.highlighted].text == "eror2"
        app.go_to(0)
        assert summary.highlighted is None
    run(check)


def test_clicking_a_title_goes_there():
    async def check(app, pilot):
        row = summary_text(app).index("Method")
        await pilot.click("#summary", offset=(4, row + 1))
        await pilot.pause()
        assert app.current is None and app.cursor == SOURCE.index("# Method")
        await pilot.press("n")
        assert app.document.suggestions[app.current].suggestion.original == "eror5"
    run(check)
