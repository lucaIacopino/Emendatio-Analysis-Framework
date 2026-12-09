"""Headless tests of the Textual interface (no terminal, no model). Run: pytest"""

import asyncio

from textual.widgets import Input, ListView

from core.chunking import chunk_document
from core.document import Document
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


def test_layout_has_one_widget_per_chunk_in_each_pane():
    async def check(app, pilot):
        n = len(app.document.chunks)
        assert len(app.query("#original .chunk")) == n
        assert len(app.query("#corrected .chunk")) == n
        assert len(app.query_one("#sidebar", ListView).children) == n
        assert app.query_one("#orig-2").has_class("code")
    run(check)


def test_keyboard_moves_the_active_chunk_in_both_panes():
    async def check(app, pilot):
        assert app.active == 0 and app.query_one("#orig-0").has_class("active")
        await pilot.press("down")
        await pilot.pause()
        assert app.active == 1
        assert app.query_one("#orig-1").has_class("active")
        assert app.query_one("#corr-1").has_class("active")
        assert not app.query_one("#orig-0").has_class("active")
    run(check)


def test_clicking_the_sidebar_selects_a_chunk():
    async def check(app, pilot):
        sidebar = app.query_one("#sidebar", ListView)
        await pilot.click(sidebar.children[3])
        await pilot.pause()
        assert app.active == 3
    run(check)


def test_text_with_brackets_is_shown_literally():
    source = "Press [red] to start and close with [/b] here.\n"
    async def main():
        document = Document(source, chunk_document(source, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m")
        async with app.run_test() as pilot:          # would crash with markup parsing
            await pilot.pause()
            assert "[/b]" in str(app.query_one("#orig-0").render())
    asyncio.run(main())


def test_every_toolbar_button_has_a_key_and_the_same_action():
    from ui.app import TOOLBAR
    bound = {getattr(b, 'action', None) or b[1] for b in EmendatioApp.BINDINGS}
    assert all(action in bound for _, _, _, action in TOOLBAR)

    async def check(app, pilot):
        await pilot.press("s")                           # key
        await pilot.click("#btn-save")                   # button
        await pilot.pause()
        assert len(app._notifications) == 2              # same action, twice
    run(check)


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
            assert app.query_one("#side-1").has_class("has_suggestions")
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
            await pilot.press("down", "down")             # while the worker runs
            await pilot.pause()
            assert app.active == 2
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
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=u3_analyzer)
        async with app.run_test(size=(120, 40)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await test(app, pilot, document)
    asyncio.run(main())


def test_first_suggestion_is_current_and_highlighted():
    async def check(app, pilot, doc):
        s = doc.suggestions[app.current]
        assert s.suggestion.original == "results shows"          # first in the text
        assert "Suggestion 1/3" in str(app.query_one("#details").render())
        spans = app.original_text(0).spans
        assert any("on #c0392b" in str(sp.style) for sp in spans)  # current: strong red
    run_u3(check)


def test_accept_moves_to_next_and_updates_the_corrected_pane():
    async def check(app, pilot, doc):
        first = app.current
        await pilot.press("a")
        await pilot.pause()
        assert doc.suggestions[first].state == "accepted"
        assert app.current != first
        assert "results show that" in str(app.query_one("#corr-0").render())
    run_u3(check)


def test_conflict_is_blocked_and_explained():
    async def check(app, pilot, doc):
        await pilot.press("a")                     # accept "results shows" -> "results show"
        await pilot.pause()
        conflicting = [s.id for s in doc.suggestions.values()
                       if s.suggestion.original == "shows that"][0]
        app.set_current(conflicting)
        await pilot.pause()
        assert "Blocked" in str(app.query_one("#details").render())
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


def test_next_crosses_chunks_and_sets_the_active_chunk():
    async def check(app, pilot, doc):
        await pilot.press("n", "n", "n")           # 3 suggestions in chunk 0 -> 1 in chunk 1
        await pilot.pause()
        assert doc.suggestions[app.current].suggestion.original == "experiments was"
        assert app.active == 1
    run_u3(check)


# --- U3 refinements: hints, button states, clicks, word navigation (D-44) ----------
def test_hints_and_buttons_follow_the_situation():
    async def check(app, pilot, doc):
        assert "a accept" in str(app.query_one("#details").render())
        assert not app.query_one("#btn-accept").disabled
        assert app.query_one("#btn-revert").disabled
        first = app.current
        await pilot.press("a")
        conflicting = [s.id for s in doc.suggestions.values()
                       if s.suggestion.original == "shows that"][0]
        app.set_current(conflicting)
        await pilot.pause()
        details = str(app.query_one("#details").render())
        assert "b go to the blocking suggestion" in details
        assert app.query_one("#btn-accept").disabled and not app.query_one("#btn-ignore").disabled
        await pilot.press("b")                      # jumps to the blocker
        assert app.current == first
        assert "r revert" in str(app.query_one("#details").render())
        assert not app.query_one("#btn-revert").disabled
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


def test_clicking_a_highlighted_word_selects_it_in_both_panes():
    async def check(app, pilot, doc):
        target = [s.id for s in doc.suggestions.values()
                  if s.suggestion.original == "the the"][0]
        for pane in ("orig", "corr"):
            app.set_current(None)
            widget = app.query_one(f"#{pane}-0")
            line = widget.render_line(0).text
            x = line.index("the the") + 5            # second "the": the effective edit
            await pilot.click(f"#{pane}-0", offset=(x, 0))
            await pilot.pause()
            assert app.current == target, pane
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
