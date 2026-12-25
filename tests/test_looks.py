"""Visual styles (D-47): selection from the configuration, scoping, palette per mode."""

import asyncio

import pytest

from core.chunking import chunk_document
from core.document import Document
from tests.ui_helpers import style_of
from ui.app import EmendatioApp
from ui.looks import (DEFAULT_LOOK, HIGHLIGHT, LOOKS, SYNTAX, LookError, resolve_look,
                      scoped)

TEXT = "First paragraph of the text, with a few words in it.\n\nSecond paragraph here."


def make_app(look=None, mode=None):
    document = Document(TEXT, chunk_document(TEXT, 1, 200))
    return EmendatioApp(document, "md", "t.md", "m", look=look, mode=mode)


def test_resolve_defaults():
    look, mode = resolve_look(None, None)
    assert (look.name, mode) == (DEFAULT_LOOK, "dark")


def test_resolve_is_case_insensitive():
    look, mode = resolve_look(" Linear ", "LIGHT")
    assert (look.name, mode) == ("linear", "light")


def test_unknown_look_lists_the_available_ones():
    with pytest.raises(LookError) as error:
        resolve_look("neon", "dark")
    for name in LOOKS:
        assert name in str(error.value)


def test_unknown_mode():
    with pytest.raises(LookError):
        resolve_look("cards", "sepia")


def test_scoped_prefixes_every_selector():
    css = scoped("#a, .b c { color: red; }\nHeader { height: 1; }", "look-x")
    assert "App.look-x #a, App.look-x .b c {" in css
    assert "App.look-x Header {" in css


@pytest.mark.parametrize("name", list(LOOKS))
@pytest.mark.parametrize("mode", ["dark", "light"])
def test_every_look_starts(name, mode):
    async def run():
        app = make_app(name, mode)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            look = LOOKS[name]
            assert app.has_class(look.css_class)
            assert app.theme == look.theme(mode).name
            assert app.mode == mode
    asyncio.run(run())


def test_highlights_follow_a_theme_change():
    """Ctrl+P can pick any theme: the colours of the text follow its mode."""
    async def run():
        document = Document("# Title\n\nText.\n", chunk_document("# Title\n\nText.\n", 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m", look="cards", mode="dark")
        async with app.run_test(size=(120, 36)) as pilot:
            heading = lambda: str(style_of(app, "Title").color.name)
            await pilot.pause()
            assert heading() in SYNTAX["dark"]["heading"]
            app.theme = "textual-light"
            await pilot.pause()
            assert app.mode == "light" and heading() in SYNTAX["light"]["heading"]
            app.theme = LOOKS["cards"].dark.name
            await pilot.pause()
            assert app.mode == "dark" and heading() in SYNTAX["dark"]["heading"]
    asyncio.run(run())


def test_the_two_modes_have_the_same_highlights():
    assert HIGHLIGHT["dark"].keys() == HIGHLIGHT["light"].keys()
    assert SYNTAX["dark"].keys() == SYNTAX["light"].keys()
