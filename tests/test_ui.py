"""Headless tests of the Textual interface (no terminal, no model). Run: pytest"""

import asyncio

from textual.widgets import ListView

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
    bound = {b[1] for b in EmendatioApp.BINDINGS}
    assert all(action in bound for _, _, _, action in TOOLBAR)

    async def check(app, pilot):
        await pilot.press("a")                           # key
        await pilot.click("#btn-accept")                 # button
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
