"""C-09 / D-52: settings inside the app, saved per user (XDG), never in the run logs."""

import asyncio

import pytest

import main
from core.chunking import chunk_document
from core.document import Document
from ui.app import EmendatioApp
from ui.looks import LookError
from ui.settings import (SettingsScreen, load_user_settings, save_user_settings,
                         ui_preferences, user_settings_path)

TEXT = "First paragraph of the text.\n\nSecond paragraph here.\n"


@pytest.fixture
def xdg(tmp_path, monkeypatch):
    """A private XDG_CONFIG_HOME: tests never touch the real ~/.config."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    return tmp_path


def test_settings_path_follows_xdg(xdg, monkeypatch):
    assert user_settings_path() == xdg / "emendatio" / "settings.toml"
    monkeypatch.delenv("XDG_CONFIG_HOME")
    monkeypatch.setenv("HOME", str(xdg))
    assert user_settings_path() == xdg / ".config" / "emendatio" / "settings.toml"


def test_save_and_load(xdg):
    assert load_user_settings() == ({}, None)                 # no file yet: normal
    path = save_user_settings("studio", "light")
    assert path.is_file()
    assert load_user_settings() == ({"ui": {"look": "studio", "mode": "light"}}, None)


def test_a_broken_file_is_ignored_with_a_warning(xdg):
    path = user_settings_path()
    path.parent.mkdir(parents=True)
    path.write_text("[ui\nbroken", encoding="utf-8")
    settings, warning = load_user_settings()
    assert settings == {} and "ignored" in warning


def test_user_choices_override_ui_without_changing_the_config():
    config = {"ui": {"look": "cards", "mode": "dark"}, "llm": {}}
    settings = {"ui": {"look": "glass", "mode": 3, "other": "x"}}
    assert ui_preferences(config, settings) == {"look": "glass", "mode": "dark"}
    assert config["ui"] == {"look": "cards", "mode": "dark"}  # run logs stay clean


def test_wrong_user_value_falls_back_to_the_defaults(xdg, capsys):
    path = user_settings_path()
    path.parent.mkdir(parents=True)
    path.write_text('[ui]\nlook = "neon"\n', encoding="utf-8")
    look, mode = main.choose_look({"ui": {"look": "paper", "mode": "light"}})
    assert (look.name, mode) == ("paper", "light")
    assert "neon" in capsys.readouterr().out


def test_wrong_default_value_is_an_error(xdg):
    with pytest.raises(LookError):
        main.choose_look({"ui": {"look": "neon"}})


# --- the dialog ---------------------------------------------------------------------
def run(test):
    async def go():
        document = Document(TEXT, chunk_document(TEXT, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m", look="cards", mode="dark")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            await test(app, pilot)
    asyncio.run(go())


def test_preview_then_cancel_restores_everything(xdg):
    async def check(app, pilot):
        await pilot.press("o")
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)
        await pilot.click("#look-linear")
        await pilot.click("#mode-light")
        await pilot.pause()
        assert (app.look.name, app.mode) == ("linear", "light")       # live preview
        assert app.has_class("look-linear") and not app.has_class("look-cards")
        await pilot.press("c")
        await pilot.pause()
        assert (app.look.name, app.mode) == ("cards", "dark")
        assert app.theme == "emendatio-cards-dark"
        assert not user_settings_path().exists()
    run(check)


def test_save_keeps_the_choice_and_writes_the_file(xdg):
    async def check(app, pilot):
        await pilot.press("o")
        await pilot.pause()
        width_before = app.toolbar_width
        await pilot.click("#look-linear")                            # wider buttons than cards
        await pilot.pause()
        await pilot.press("S")                                       # Caps Lock too
        await pilot.pause()
        assert not isinstance(app.screen, SettingsScreen)
        assert app.look.name == "linear"
        assert load_user_settings()[0] == {"ui": {"look": "linear", "mode": "dark"}}
        buttons = list(app.query("#toolbar Button"))                 # re-measured (C-10)
        assert app.toolbar_width == buttons[-1].region.right - buttons[0].region.x
        assert app.toolbar_width != width_before
    run(check)


def test_settings_are_in_the_command_palette(xdg):
    async def check(app, pilot):
        titles = [command.title for command in app.get_system_commands(app.screen)]
        assert "Settings" in titles
    run(check)


def test_toolbar_is_measured_again_even_if_its_size_does_not_change(xdg):
    """glass -> studio: same toolbar size, different buttons. Without an explicit
    new measure the old width would stay (no resize event to trigger it)."""
    async def go():
        document = Document(TEXT, chunk_document(TEXT, 1, 200))
        app = EmendatioApp(document, "md", "t.md", "m", look="glass", mode="dark")
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            glass_width = app.toolbar_width
            await pilot.press("o")
            await pilot.pause()
            await pilot.click("#look-studio")
            await pilot.pause()
            buttons = list(app.query("#toolbar Button"))
            assert app.toolbar_width == buttons[-1].region.right - buttons[0].region.x
            assert app.toolbar_width != glass_width
    asyncio.run(go())
