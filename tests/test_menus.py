"""Menu bar, bottom bar and help (D-67, D-74): mouse and keyboard, one table."""

import asyncio

import pytest
from textual.widgets import OptionList

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from llm.schema import AnalysisResult, Suggestion
from ui.app import EmendatioApp
from ui.commands import COMMANDS, MENUS
from ui.help import HelpScreen
from ui.looks import LOOKS
from ui.menus import MenuScreen
from ui.settings import SettingsScreen

SOURCE = "The results shows it.\n\nThe datas is here.\n"


def analyzer(context, target):
    found = [Suggestion(original=o, replacement=r, category="grammar", severity="error",
                        explanation="x")
             for o, r in (("shows", "show"), ("datas", "data")) if o in target]
    return AnalysisResult(has_errors=bool(found), suggestions=found), \
        anchor_suggestions(target, found)


def run(test, size=(120, 36), source=SOURCE, **options):
    async def main():
        document = Document(source, chunk_document(source, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=analyzer, **options)
        async with app.run_test(size=size) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await test(app, pilot)
    asyncio.run(main())


def title_of(name):
    return f"#menu-{[title for title, _ in MENUS].index(name)}"


async def choose(app, pilot, menu, action):
    """Open a menu with the mouse and click one item."""
    await pilot.click(title_of(menu))
    await pilot.pause()
    assert isinstance(app.screen, MenuScreen)
    row = app.screen.items.index(action)
    await pilot.click("#menu-box", offset=(5, row + 1))         # under the border
    await pilot.pause()
    await pilot.pause()


# --- the table ------------------------------------------------------------------------
def test_every_command_exists_and_every_menu_item_is_a_command():
    for action in COMMANDS:
        assert hasattr(EmendatioApp, f"action_{action.split('(')[0]}"), action
    for _, actions in MENUS:
        assert all(a in COMMANDS for a in actions if a is not None)
    in_menus = {a for _, actions in MENUS for a in actions}
    assert set(COMMANDS) - in_menus == {"menu"}                 # nothing hidden


def test_no_key_has_two_commands():
    keys = [key for command in COMMANDS.values() if command.key
            for key in command.key.split(",")]
    assert len(keys) == len(set(keys))


def test_the_menus_agreed_and_the_keys_of_before():
    assert [title for title, _ in MENUS] == ["File", "Edit", "Review", "View", "Analysis",
                                             "Settings", "Help"]
    before = {"a": "accept", "i": "ignore", "e": "edit", "u": "undo", "r": "revert",
              "p": "previous", "n": "next", "ctrl+r": "reanalyze", "s": "save",
              "b": "goto_blocker", "o": "settings", "q": "quit", "h": "step(-1)",
              "l": "step(1)", "left": "step(-1)", "right": "step(1)"}
    now = {key: action for action, command in COMMANDS.items() if command.key
           for key in command.key.split(",")}
    assert before.items() <= now.items()


# --- menu bar ---------------------------------------------------------------------------
def test_a_menu_with_the_mouse():
    async def check(app, pilot):
        await choose(app, pilot, "Review", "accept")
        assert app.document.suggestions[0].state == "accepted"
        await choose(app, pilot, "Edit", "undo")
        assert app.document.suggestions[0].state == "pending"
        await choose(app, pilot, "View", "summary_style('list')")
        assert app.summary_style == "list"
        await choose(app, pilot, "Settings", "settings")
        assert isinstance(app.screen, SettingsScreen)
    run(check)


def test_a_menu_with_the_keyboard():
    async def check(app, pilot):
        await pilot.press("m")                                  # File: Quit is the only one
        assert app.screen.index == 0
        await pilot.press("right", "right")                     # Review
        await pilot.pause()
        assert app.screen.index == 2
        await pilot.press("down", "enter")                      # Accept, then Ignore
        await pilot.pause()
        await pilot.pause()
        assert not isinstance(app.screen, MenuScreen)
        assert app.document.suggestions[0].state == "rejected"
        await pilot.press("f10", "left")                        # around to the last one
        await pilot.pause()
        assert app.screen.index == len(MENUS) - 1
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, MenuScreen)
    run(check)


def test_the_key_of_an_item_works_in_its_open_menu_only():
    async def check(app, pilot):
        await pilot.press("m")
        await pilot.press("a")                                  # File has no "a"
        assert isinstance(app.screen, MenuScreen)
        assert app.document.suggestions[0].state == "pending"
        await pilot.press("right", "right")
        await pilot.pause()
        await pilot.press("A")                                  # Review does, Caps Lock too
        await pilot.pause()
        await pilot.pause()
        assert app.document.suggestions[0].state == "accepted"
    run(check)


def test_items_that_cannot_act_are_disabled():
    async def check(app, pilot):
        await pilot.click(title_of("Review"))
        await pilot.pause()
        box, items = app.screen.query_one(OptionList), app.screen.items
        disabled = {items[int(o.id)] for o in box.options if o.disabled}
        assert {"revert", "goto_blocker", "previous", "step(-1)"} <= disabled
        assert not {"accept", "ignore", "next"} & disabled
        await pilot.press("r")                                  # its key does nothing
        assert isinstance(app.screen, MenuScreen)
    run(check)


def test_clicking_another_title_or_outside():
    async def check(app, pilot):
        await pilot.click(title_of("File"))
        await pilot.pause()
        title = app.query_one(title_of("View")).region
        await pilot.click(offset=(title.x + 1, title.y))        # the other menu opens
        await pilot.pause()
        assert app.screen.index == 3
        await pilot.click(offset=(100, 30))                     # elsewhere: closed
        await pilot.pause()
        assert not isinstance(app.screen, MenuScreen)
        assert not app.query(".-open")
    run(check)


def test_the_view_menu_shows_what_is_chosen():
    async def check(app, pilot):
        await pilot.press("g")
        await pilot.click(title_of("View"))
        await pilot.pause()
        prompts = [str(o.prompt) for o in app.screen.query_one(OptionList).options]
        assert prompts[0].startswith(" ○ Line numbers") and prompts[0].endswith("g ")
        assert prompts[1].startswith(" ● Error summary: tree")
        assert prompts[2].startswith(" ○ Error summary: list")
    run(check)


CHAPTERS = "# One\n\nThe results shows it.\n\n# Two\n\nThe datas is here.\n"


def test_chapters_from_the_view_menu():
    """D-83: with the mouse too, for the terminals that keep Ctrl+arrows."""
    async def check(app, pilot):
        await pilot.press("n")
        await choose(app, pilot, "View", "chapter(1)")
        assert app.current == 1
        await pilot.click(title_of("View"))
        await pilot.pause()
        options = app.screen.query_one(OptionList).options
        following, before = [o for o in options if "chapter" in str(o.prompt)]
        assert str(following.prompt).endswith("^↓ ") and following.disabled
        assert str(before.prompt).endswith("^↑ ") and not before.disabled
        await pilot.press("ctrl+up")                           # its key, in the open menu
        await pilot.pause()
        await pilot.pause()
        assert app.current == 0 and not isinstance(app.screen, MenuScreen)
        await click_command(app, pilot, "^↓ chapter")
        assert app.current == 1
    run(check, source=CHAPTERS)


def test_every_menu_is_inside_a_small_terminal():
    async def check(app, pilot):
        for index in range(len(MENUS)):
            app.open_menu(index)
            await pilot.pause()
            await pilot.pause()
            region = app.screen.query_one("#menu-box").region
            assert region.right <= 80 and region.bottom <= 24, MENUS[index][0]
            await pilot.press("escape")
    run(check, size=(80, 24))


# --- bottom bar ----------------------------------------------------------------------------
async def click_command(app, pilot, words):
    bar = app.query_one("#commands")
    for y in range(bar.size.height):
        x = bar.render_line(y).text.find(words)
        if x >= 0:
            await pilot.click(bar, offset=(x + bar.gutter.left, y + bar.gutter.top))
            await pilot.pause()
            await pilot.pause()
            return
    raise AssertionError(f"{words!r} is not in the bottom bar")


def test_commands_of_the_bottom_bar_are_clickable():
    async def check(app, pilot):
        await click_command(app, pilot, "a accept")
        assert app.document.suggestions[0].state == "accepted"
        await click_command(app, pilot, "← error")              # nothing after: no →
        assert app.current == 0
        await click_command(app, pilot, "→ error")
        assert app.current == 1
        await click_command(app, pilot, "m menu")
        assert isinstance(app.screen, MenuScreen)
    run(check)


@pytest.mark.parametrize("look", list(LOOKS))
def test_the_bottom_bar_takes_more_rows_when_narrow(look):
    async def check(app, pilot):
        bar = app.query_one("#commands")
        wide = bar.size.height
        await pilot.resize_terminal(60, 30)
        await pilot.pause()
        await pilot.pause()
        shown = [bar.render_line(y).text.strip() for y in range(bar.size.height)]
        assert bar.size.height > wide == 1 and bar.region.bottom <= 30
        assert shown[-1].endswith("q quit") and shown[0].startswith("a accept")
        assert all(row[1:2] in (" ", "r") for row in shown)     # rows start with a key
    run(check, size=(160, 30), look=look)


# --- help ------------------------------------------------------------------------------------
def test_help_lists_every_key():
    async def check(app, pilot):
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpScreen)
        text = app.screen.content().plain
        for command in COMMANDS.values():
            if command.key and command.action != "menu":
                assert command.label.rstrip("…") in text
        assert "Ctrl+↓    Next chapter" in text and "Ctrl+r" in text and "→ l" in text
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, HelpScreen)
    run(check)
