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
