"""Visual styles (D-47): selection from the configuration, scoping, palette per mode."""

import asyncio

import pytest

from core.chunking import chunk_document
from core.document import Document
from ui.app import EmendatioApp
from ui.looks import DEFAULT_LOOK, HIGHLIGHT, LOOKS, LookError, resolve_look, scoped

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
            assert app.hl == HIGHLIGHT[mode]
            label = str(app.query_one("#btn-accept").label)
            assert "Accept" in label and "a" in label      # every button shows its key
    asyncio.run(run())


def test_highlights_follow_a_theme_change():
    """Ctrl+P can pick any theme: the highlight tones follow its mode."""
    async def run():
        app = make_app("cards", "dark")
        async with app.run_test(size=(120, 36)) as pilot:
            app.theme = "textual-light"
            await pilot.pause()
            assert app.mode == "light" and app.hl == HIGHLIGHT["light"]
            app.theme = LOOKS["cards"].dark.name
            await pilot.pause()
            assert app.mode == "dark" and app.hl == HIGHLIGHT["dark"]
    asyncio.run(run())


@pytest.mark.parametrize("name", list(LOOKS))
def test_toolbar_goes_on_two_rows_only_when_it_does_not_fit(name):
    """C-10 / D-51: wide terminal one row; narrow terminal two rows, nothing cut."""
    async def run():
        app = make_app(name, "dark")
        async with app.run_test(size=(140, 30)) as pilot:
            await pilot.pause()
            toolbar = app.query_one("#toolbar")
            assert not toolbar.has_class("-two-rows")
            await pilot.resize_terminal(80, 30)
            await pilot.pause()
            accept, save = app.query_one("#btn-accept").region, app.query_one("#btn-save").region
            assert toolbar.has_class("-two-rows")
            assert save.right <= 80 and save.y == accept.y + 1     # second row, visible
            await pilot.resize_terminal(140, 30)
            await pilot.pause()
            assert not toolbar.has_class("-two-rows")
    asyncio.run(run())
