"""Headless tests of the Textual interface (no terminal, no model). Run: pytest"""

import asyncio

from textual.widgets import Input

from core.chunking import chunk_document
from core.document import Document
from tests.ui_helpers import (canvas, click_words, pane_text, side_text, style_of,
                              summary_text)
from ui.app import EmendatioApp

SOURCE = ("# Title\n\nFirst paragraph with enough words to be a chunk on its own.\n\n"
          "```\ncode block\n```\n\nSecond paragraph, also long enough to stay alone here.\n")


def make_app() -> EmendatioApp:
    document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
    return EmendatioApp(document, "md", "test.md", "fake-model · English")


def run(test):
    """Run an async UI test with a headless app."""
    async def main():
        app = make_app()
        async with app.run_test(size=(120, 40)) as pilot:
            await test(app, pilot)
    asyncio.run(main())


def test_the_pane_shows_the_whole_text_with_its_line_numbers():
    async def check(app, pilot):
        assert pane_text(app) == SOURCE.rstrip("\n")
        rows = canvas(app)                       # wrapped rows have no number
        assert [n for n, _, _ in rows if n] == [str(n) for n in range(1, 10)]
        [note] = [side for n, _, side in rows if n == "5"]
        assert note == "code block · not analyzed"                   # on its first line
    run(check)


def test_up_and_down_move_between_sections_or_chunks():
    """One heading only: one section, so nowhere to go; plain text: the chunks."""
    async def check(app, pilot):
        await pilot.press("down")
        assert app.cursor == 0
    run(check)

    async def plain():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "txt", "test.txt", "m")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("down")
            assert app.cursor == SOURCE.index("First")
            await pilot.press("down", "up")
            assert app.cursor == SOURCE.index("First")
    asyncio.run(plain())


def test_clicking_the_text_moves_the_cursor_to_that_line():
    async def check(app, pilot):
        await click_words(pilot, app, "Second")
        assert app.cursor == SOURCE.index("Second") and app.current is None
    run(check)


def test_text_with_brackets_is_shown_literally():
    source = "Press [red] to start and close with [/b] here.\n"
    async def main():
        document = Document(source, chunk_document(source, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m")
        async with app.run_test() as pilot:          # would crash with markup parsing
            await pilot.pause()
            assert pane_text(app) == source.strip()
    asyncio.run(main())


# --- U2: background analysis with a fake analyzer (no model) ---------------------
import time

from core.anchor import anchor_suggestions
from llm.analyze import AnalysisError
from llm.schema import AnalysisResult, Suggestion


def fake_analyzer(calls):
    """Finds 'paragraph' in every target, fails on 'Second', records the contexts."""
    def analyzer(context, target):
        calls.append((context, target))
        time.sleep(0.05)                                  # like a (very fast) model
        if "Second" in target:
            raise AnalysisError("invalid answer")
        found = [Suggestion(original="paragraph", replacement="section", category="word_choice",
                            severity="style", explanation="test")] if "paragraph" in target else []
        result = AnalysisResult(has_errors=bool(found), suggestions=found)
        return result, anchor_suggestions(target, found)
    return analyzer


def test_background_analysis_updates_states_and_keeps_order():
    calls = []

    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=fake_analyzer(calls))
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            states = [c.state for c in document.chunks]
            assert states == ["clean", "has_suggestions", "skipped", "error"]
            assert "Analysis failed: invalid answer" in side_text(app)
            assert "analyzed 3/3" in app.sub_title and "1 failed" in app.sub_title
            # chunks analyzed top-down, code skipped, context = previous text chunk
            assert [t.split()[0] for _, t in calls] == ["#", "First", "Second"]
            assert calls[1][0] == "# Title" and calls[2][0].startswith("First")
    asyncio.run(main())


def test_interface_stays_usable_during_the_analysis():
    calls = []

    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=fake_analyzer(calls))
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press("g")                        # while the worker runs
            await pilot.pause()
            assert not app.line_numbers
            await app.workers.wait_for_complete()
    asyncio.run(main())


def test_model_server_down_stops_the_analysis():
    def down(context, target):
        raise ConnectionError("Failed to connect to Ollama.")

    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=down)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            states = [c.state for c in document.chunks]
            assert states == ["error", "pending", "skipped", "pending"]   # stopped at once
    asyncio.run(main())


# --- U3: suggestions and commands ------------------------------------------------
U3_SOURCE = ("The results shows that the the method works.\n\n"
             "Our experiments was repeated twice on each dataset.\n")
FIXES = {"results shows": "results show", "the the": "the",
         "experiments was": "experiments were", "shows that": "indicates that"}


def u3_analyzer(context, target):
    found = [Suggestion(original=o, replacement=r, category="grammar", severity="error",
                        explanation=f"fix {o}") for o, r in FIXES.items() if o in target]
    return AnalysisResult(has_errors=bool(found), suggestions=found), \
        anchor_suggestions(target, found)


def run_u3(test):
    async def main():
        document = Document(U3_SOURCE, chunk_document(U3_SOURCE, 1, 200))
        app = EmendatioApp(document, "txt", "t.txt", "m", analyzer=u3_analyzer)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await test(app, pilot, document)
    asyncio.run(main())


def test_first_suggestion_is_current_and_highlighted():
    async def check(app, pilot, doc):
        s = doc.suggestions[app.current]
        assert s.suggestion.original == "results shows"          # first in the text
        assert "results shows → results show 1/4 · grammar · error · to decide" \
            " fix results shows" in side_text(app)                # open, with its details
        assert style_of(app, "shows").bgcolor.name == "#c0392b"  # current: strong red
    run_u3(check)


def test_accept_changes_the_text_in_place_and_moves_on():
    async def check(app, pilot, doc):
        first = app.current
        await pilot.press("a")
        await pilot.pause()
        assert doc.suggestions[first].state == "accepted"
        assert app.current != first
        assert "The results show that the the method" in pane_text(app)
        app.set_current(None)
        assert style_of(app, "show").color.name == "#98c379"         # applied: green
    run_u3(check)


def test_conflict_is_blocked_and_explained():
    async def check(app, pilot, doc):
        await pilot.press("a")                     # accept "results shows" -> "results show"
        await pilot.pause()
        conflicting = [s.id for s in doc.suggestions.values()
                       if s.suggestion.original == "shows that"][0]
        app.set_current(conflicting)
        await pilot.pause()
        assert "Blocked: it changes the same words" in side_text(app)
        await pilot.press("a")                     # refused, stays pending
        assert doc.suggestions[conflicting].state == "pending"
    run_u3(check)


def test_ignore_undo_and_revert():
    async def check(app, pilot, doc):
        first = app.current
        await pilot.press("i")
        assert doc.suggestions[first].state == "rejected"
        await pilot.press("u")
        assert doc.suggestions[first].state == "pending" and app.current == first
        await pilot.press("a")                     # accept: moves to the next one
        assert app.current != first
        await pilot.press("left", "left")          # back word by word: "shows that"
        assert app.current == first                # starts at the same word, in between
        await pilot.press("r")
        assert doc.suggestions[first].state == "pending"
    run_u3(check)


def test_edit_opens_a_dialog_and_applies_the_text():
    async def check(app, pilot, doc):
        first = app.current
        await pilot.press("e")
        await pilot.pause()
        field = app.screen.query_one("#edit-input", Input)
        field.value = "results indicate"
        await pilot.press("enter")
        await pilot.pause()
        assert doc.suggestions[first].state == "edited"
        assert doc.chunk_text(0).startswith("The results indicate that")
    run_u3(check)


def test_next_crosses_chunks():
    async def check(app, pilot, doc):
        await pilot.press("n", "n", "n")           # 3 suggestions in chunk 0 -> 1 in chunk 1
        await pilot.pause()
        assert doc.suggestions[app.current].suggestion.original == "experiments was"
        assert app.cursor == U3_SOURCE.index("was")
    run_u3(check)


# --- U3 refinements: hints, button states, clicks, word navigation (D-44) ----------
def shown(app):
    """The commands in the bottom bar."""
    return [action for action, _, _ in app.available()]


def test_the_bottom_bar_has_only_the_commands_that_can_act():
    async def check(app, pilot, doc):
        assert {"accept", "ignore", "edit"} <= set(shown(app))
        assert "revert" not in shown(app) and "undo" not in shown(app)
        assert "a accept" in str(app.query_one("#commands").render())
        first = app.current
        await pilot.press("a")
        assert "undo" in shown(app)
        conflicting = [s.id for s in doc.suggestions.values()
                       if s.suggestion.original == "shows that"][0]
        app.set_current(conflicting)
        await pilot.pause()
        assert "goto_blocker" in shown(app) and "ignore" in shown(app)
        assert "accept" not in shown(app) and "edit" not in shown(app)
        await pilot.press("b")                      # jumps to the blocker
        assert app.current == first
        assert "revert" in shown(app) and "ignore" not in shown(app)
    run_u3(check)


def test_left_right_visit_decided_suggestions_while_n_skips_them():
    async def check(app, pilot, doc):
        first = app.current
        await pilot.press("i")                      # ignored -> moves on
        await pilot.press("p")                      # previous *pending*: not the ignored one
        assert app.current != first
        await pilot.press("left")                   # word by word: the ignored one too
        while app.current != first and doc.previous_suggestion(app.current) is not None:
            await pilot.press("left")
        assert app.current == first
    run_u3(check)


def test_clicking_the_words_the_suggestion_or_the_summary_selects_it():
    async def check(app, pilot, doc):
        target = [s.id for s in doc.suggestions.values()
                  if s.suggestion.original == "experiments was"][0]
        await click_words(pilot, app, "was")
        assert app.current == target
        app.set_current(None)
        await click_words(pilot, app, "was → were", "side")
        assert app.current == target
        app.set_current(None)
        await pilot.pause()
        assert summary_text(app)[3].split() == ["L3", "was"]
        await pilot.click("#summary", offset=(6, 4))          # row 3, under the border
        await pilot.pause()
        assert app.current == target
    run_u3(check)


def test_commands_work_with_caps_lock():
    async def check(app, pilot, doc):
        first = app.current
        await pilot.press("A")                      # upper-case: same as "a"
        assert doc.suggestions[first].state == "accepted"
        await pilot.press("U")
        assert doc.suggestions[first].state == "pending"
        await pilot.press("N")
        assert app.current != first
    run_u3(check)
