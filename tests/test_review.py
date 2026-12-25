"""The review pane (D-67, D-73): alignment, colours, line numbers, scrolling."""

import asyncio

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from llm.schema import AnalysisResult, Suggestion
from tests.ui_helpers import canvas, click_words, pane_text, side_text, style_of
from ui.app import EmendatioApp
from ui.looks import SYNTAX

LONG = "This explanation is long enough to need many rows in the narrow column. " * 3
SOURCE = """# Chapter one

The results shows it. The datas is here.

## Section

A line without errors.

Another line with a eror.

```
code eror
```

""" + "\n\n".join(f"Paragraph {n}. " + "Some filler words to wrap the row. " * 6
                  for n in range(1, 13)) + "\n\nThe last eror.\n"
FIXES = {"results shows": "results show", "datas": "data", "a eror": "an error",
         "last eror": "last error"}


def analyzer(context, target):
    found = [Suggestion(original=o, replacement=r, category="grammar", severity="error",
                        explanation=LONG if o == "results shows" else "Short.")
             for o, r in FIXES.items() if o in target]
    return AnalysisResult(has_errors=bool(found), suggestions=found), \
        anchor_suggestions(target, found)


def run(test, source=SOURCE, doc_format="md", size=(120, 30), analyzer=analyzer, **options):
    async def main():
        document = Document(source, chunk_document(source, 1, 200))
        app = EmendatioApp(document, doc_format, "t.md", "m", analyzer=analyzer, **options)
        async with app.run_test(size=size) as pilot:
            await app.workers.wait_for_complete()
            await pilot.press("n")                  # the first error (chunk 0 is a title)
            await pilot.pause()
            await test(app, pilot)
    asyncio.run(main())


def row_of(app, words, column):
    """Canvas row where `words` are, in the text (1) or suggestions (2) column."""
    return next(y for y, row in enumerate(canvas(app)) if words in row[column])


def sid_of(app, original):
    return next(s.id for s in app.document.suggestions.values()
                if s.suggestion.original == original)


# --- alignment ---------------------------------------------------------------------
def test_each_suggestion_starts_on_the_row_of_its_words():
    async def check(app, pilot):
        assert row_of(app, "results shows it", 1) == row_of(app, "results shows  →", 2)
        assert row_of(app, "with a eror", 1) == row_of(app, "a eror → an error", 2)
        assert row_of(app, "The last eror", 1) == row_of(app, "eror → error", 2)
    run(check)


def test_a_suggestion_on_a_wrapped_row_is_next_to_that_row():
    source = "Many words before the error, " * 8 + "here a eror.\n"

    async def check(app, pilot):
        row = row_of(app, "a eror", 1)
        assert row > 2
        assert row == row_of(app, "a eror  →", 2)
    run(check, source)


def test_a_long_explanation_pushes_only_the_next_line_with_suggestions():
    async def check(app, pilot):
        rows = canvas(app)
        heading, plain = row_of(app, "## Section", 1), row_of(app, "A line without", 1)
        first = row_of(app, "The results shows", 1)
        assert heading == first + 2 and plain == heading + 2          # not moved
        assert row_of(app, "Another line", 1) > plain + 2              # moved down...
        opened = [y for y, row in enumerate(rows) if row[2].startswith("▌")]
        assert row_of(app, "a eror → an error", 2) > max(opened)       # ...below the others
        app.set_current(sid_of(app, "last eror"))                      # closed: nothing to move
        assert row_of(app, "Another line", 1) == row_of(app, "A line without", 1) + 2
    run(check)


def test_only_the_current_suggestion_is_open():
    async def check(app, pilot):
        assert side_text(app).count("This explanation is long") == 3 and "Short." not in \
            side_text(app)
        await pilot.press("right")
        assert "This explanation" not in side_text(app)
        assert side_text(app).count("Short.") == 1
    run(check)


# --- text in place ------------------------------------------------------------------
def test_accepted_changes_are_in_the_text_and_undo_restores_it():
    async def check(app, pilot):
        before = pane_text(app)
        await pilot.press("a", "a")
        assert "The results show it. The data is here." in pane_text(app)
        assert "✓ shows → show" in side_text(app)
        await pilot.press("u", "u")
        assert pane_text(app) == before
    run(check)


def test_colours_follow_the_state():
    async def check(app, pilot):
        assert style_of(app, "shows").bgcolor.name == "#c0392b"        # current: red
        assert style_of(app, "datas").underline                        # to decide
        await pilot.press("a")
        await pilot.press("left")
        assert style_of(app, "show").bgcolor.name == "#5fb35f"         # current, applied: green
        await pilot.press("right", "i", "left")
        assert style_of(app, "datas").bgcolor.name == "#2f6fb0"        # current, ignored: blue
        await pilot.press("right")
        assert style_of(app, "datas").color.name == "#61afef"
        assert style_of(app, "show").color.name == "#98c379"
        assert style_of(app, "show").bgcolor.name != "#5fb35f"
    run(check)


def test_a_deleted_word_is_still_visible_when_selected():
    """Nothing is left to underline: the next character is marked."""
    def deleting(context, target):
        found = [Suggestion(original="the the", replacement="the", category="grammar",
                            severity="error", explanation="x")]
        return AnalysisResult(has_errors=True, suggestions=found), \
            anchor_suggestions(target, found)

    async def check(app, pilot):
        await pilot.press("a")
        assert pane_text(app) == "It is the end."
        assert style_of(app, " end").bgcolor.name == "#5fb35f"
    run(check, "It is the the end.\n", analyzer=deleting)


def test_markup_is_muted_and_errors_win_over_it():
    async def check(app, pilot):
        colour = lambda words: style_of(app, words).color.name
        assert colour("## Section") in SYNTAX["dark"]["markup"]
        assert colour("Section") in SYNTAX["dark"]["heading"]
        assert colour("code eror") in SYNTAX["dark"]["code"]
        assert style_of(app, "eror in title").bgcolor.name == "#c0392b"
    source = "# A eror in title\n\n" + SOURCE
    run(check, source, analyzer=lambda c, t: (lambda f: (
        AnalysisResult(has_errors=bool(f), suggestions=f), anchor_suggestions(t, f)))(
        [Suggestion(original="eror", replacement="error", category="spelling",
                    severity="error", explanation="x")] if "title" in t else []))


# --- line numbers --------------------------------------------------------------------
def test_line_numbers_are_the_hard_lines_and_can_be_hidden():
    async def check(app, pilot):
        numbers = {n: text for n, text, _ in canvas(app) if n}
        lines = SOURCE.split("\n")
        assert list(numbers) == [str(n) for n in range(1, len(lines))]
        assert all(lines[int(n) - 1].startswith(text.strip()[:20])
                   for n, text in numbers.items())
        text = pane_text(app)
        await pilot.press("g")
        assert all(n == "" for n, _, _ in canvas(app)) and pane_text(app) == text
    run(check)


def test_numbers_and_notices_have_their_own_colours():
    async def check(app, pilot):
        view = app.query_one("#text")
        strips = [list(view._draw(y)) for y in range(len(view.layout_.rows))]
        colour = lambda words: next(s.style.color.name for strip in strips for s in strip
                                    if words in s.text)
        number = lambda n: next(strip[0].style for strip in strips
                                if strip[0].text.strip() == n)
        plain = colour("A line without errors.")
        assert colour("code block · not analyzed") != plain
        assert number("1").color.name != plain
        assert number("3").bold and not number("1").bold        # the current line
        assert colour("│") != plain
    run(check)


# --- moving ------------------------------------------------------------------------------
def visible(app, words, column=1):
    view = app.query_one("#text")
    return 0 <= row_of(app, words, column) - view.scroll_offset.y < view.size.height


def test_the_current_error_and_its_explanation_are_brought_into_view():
    async def check(app, pilot):
        assert not visible(app, "The last eror")
        await pilot.press("n", "n", "n")
        await pilot.pause()
        assert app.current == sid_of(app, "last eror")
        assert visible(app, "The last eror") and visible(app, "Short.", 2)
        await pilot.press("p", "p", "p")
        await pilot.pause()
        assert visible(app, "The results shows")
    run(check)


def test_selecting_a_visible_error_does_not_move_its_row():
    async def check(app, pilot):
        view = app.query_one("#text")
        assert app.current == sid_of(app, "results shows")   # long, open: it will close
        view.scroll_to(y=8, animate=False)
        await pilot.pause()
        before = row_of(app, "Another line", 1) - view.scroll_offset.y
        await click_words(pilot, app, "a eror → an error", "side")
        assert row_of(app, "Another line", 1) - view.scroll_offset.y == before
    run(check)


def test_the_explanation_is_visible_even_if_the_words_already_are():
    async def check(app, pilot):
        view = app.query_one("#text")
        app.go_to(0)
        row = row_of(app, "results shows it", 1)
        view.scroll_to(y=0, animate=False)
        await pilot.resize_terminal(120, 11)                 # the error is near the bottom
        await pilot.pause()
        assert row == 2 and view.size.height < 9
        app.set_current(sid_of(app, "a eror"))
        await pilot.pause()
        view.scroll_to(y=row_of(app, "Another line", 1) - view.size.height + 1, animate=False)
        await pilot.pause()
        app.set_current(sid_of(app, "a eror"))
        await pilot.pause()
        assert visible(app, "Another line") and visible(app, "Short.", 2)
    run(check)


def test_the_explanation_stays_visible_when_the_pane_loses_a_row():
    """The bottom bar takes one more row when more commands are available."""
    async def check(app, pilot):
        view = app.query_one("#text")
        app.set_current(sid_of(app, "a eror"))
        await pilot.pause()
        last = row_of(app, "Short.", 2)
        view.scroll_to(y=last - view.size.height + 1, animate=False)    # the last visible
        await pilot.pause()
        y, height = view.scroll_offset.y, view.size.height
        assert y > 0 and visible(app, "Short.", 2)
        await pilot.resize_terminal(120, 14)
        await pilot.pause()
        assert view.size.height == height - 1
        assert view.scroll_offset.y == y + 1                 # as little as possible
        view.scroll_to(y=y + 3, animate=False)               # now there are rows to spare
        await pilot.pause()
        await pilot.resize_terminal(120, 13)
        await pilot.pause()
        assert view.scroll_offset.y == y + 3 and visible(app, "Short.", 2)
        view.scroll_to(y=0, animate=False)                   # reading somewhere else
        await pilot.pause()
        assert not visible(app, "Short.", 2)
        await pilot.resize_terminal(120, 12)
        await pilot.pause()
        assert view.scroll_offset.y == 0                     # not brought back
    run(check, size=(120, 15))


def test_page_keys_scroll_and_keep_the_current_error():
    async def check(app, pilot):
        view, current = app.query_one("#text"), app.current
        await pilot.press("pagedown")
        await pilot.pause()
        assert view.scroll_y > 0 and app.current == current
        await pilot.press("pageup")
        await pilot.pause()
        assert view.scroll_y == 0
    run(check)


def test_sections_with_up_and_down():
    async def check(app, pilot):
        await pilot.press("down")
        assert app.current == sid_of(app, "a eror")          # first error of "Section"
        await pilot.press("down")                            # no more sections
        assert app.current == sid_of(app, "a eror")
        await pilot.press("K")                               # like ↑, Caps Lock too
        assert app.current == sid_of(app, "results shows")
    run(check)


def test_a_section_without_errors_puts_the_cursor_on_its_heading():
    source = "# One\n\nThe results shows it.\n\n## Two\n\nClean.\n\n## Three\n\nThe datas.\n"

    async def check(app, pilot):
        await pilot.press("down")
        assert app.current is None and app.cursor == source.index("## Two")
        await pilot.press("n")                               # from the cursor on
        assert app.current == sid_of(app, "datas")
        app.go_to(source.index("## Two"))
        await pilot.press("p")
        assert app.current == sid_of(app, "results shows")
    run(check, source)


CHAPTERS = """Before any title, the datas.

# One

The results shows it.

## One, second section

Clean.

# Two

Clean.

## Two, second section

With a eror.

# Three

Nothing here.
"""


def test_chapters_with_ctrl_up_and_down():
    """D-83: like the sections, one level above."""
    async def check(app, pilot):
        app.go_to(0)                                         # before the first title
        await pilot.press("ctrl+down")
        assert app.current == sid_of(app, "results shows")
        await pilot.press("ctrl+down")                       # past the section of "One"
        assert app.current == sid_of(app, "a eror")          # first error, in a section
        await pilot.press("ctrl+down")                       # no errors: on the title
        assert app.current is None and app.cursor == CHAPTERS.index("# Three")
        await pilot.press("ctrl+down")                       # no more chapters
        assert app.cursor == CHAPTERS.index("# Three")
        await pilot.press("ctrl+up")
        assert app.current == sid_of(app, "a eror")
        await pilot.press("ctrl+up")                         # from inside a chapter: the one
        assert app.current == sid_of(app, "results shows")   # before, like ↑ for sections
        await pilot.press("ctrl+up", "ctrl+up")
        assert app.current == sid_of(app, "datas")
    run(check, CHAPTERS)


def test_the_commands_for_the_chapters_are_there_only_if_they_can_act():
    def shown(app):
        return [(key, label) for action, key, label in app.available()
                if action.startswith("chapter")]

    async def several(app, pilot):
        app.go_to(0)
        assert shown(app) == [("^↓", "chapter")]             # in the first one
        await pilot.press("ctrl+down")
        assert shown(app) == [("^↑", ""), ("^↓", "chapter")]
        await pilot.press("ctrl+down", "ctrl+down")
        assert shown(app) == [("^↑", "chapter")]             # in the last one
    run(several, CHAPTERS)

    async def one(app, pilot):
        cursor = app.cursor
        assert shown(app) == []
        said = []
        app.notify = lambda message, **options: said.append(message)
        await pilot.press("ctrl+down", "ctrl+up")
        assert app.cursor == cursor and said == ["No other chapter in this direction."] * 2
    run(one, "# One\n\nThe datas.\n\n## Section\n\nA eror.\n")
    run(one, "The datas.\n\nWith a eror.\n", doc_format="txt")


def test_a_resize_wraps_again_and_keeps_the_alignment():
    async def check(app, pilot):
        await pilot.resize_terminal(80, 30)
        await pilot.pause()
        await pilot.pause()
        assert pane_text(app) == SOURCE.replace(" \n", "\n").rstrip("\n")
        assert row_of(app, "The last", 1) == row_of(app, "eror → error", 2)
        view = app.query_one("#text")
        assert view.virtual_size.width == view.scrollable_content_region.width
    run(check)


def test_a_long_document_is_fast_enough():
    """A thesis of ~3000 lines: selecting an error must stay far below a second."""
    import time
    source = "\n\n".join(f"## Section {n}\n\nThe results shows it number {n}. " +
                         "Filler words here. " * 30 for n in range(700)) + "\n"

    async def check(app, pilot):
        start = time.perf_counter()
        app.set_current(next(iter(app.document.suggestions)))
        assert time.perf_counter() - start < 2
    async def main():
        document = Document(source, chunk_document(source, 1, 200))
        for item in document.chunks:
            result, anchors = analyzer("", item.chunk.text)
            document.set_analysis(item.chunk.id, result, anchors, "")
        app = EmendatioApp(document, "md", "t.md", "m")
        async with app.run_test(size=(120, 30)) as pilot:
            await check(app, pilot)
    asyncio.run(main())
