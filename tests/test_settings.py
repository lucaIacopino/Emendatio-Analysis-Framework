"""C-09 / D-52: settings inside the app, saved per user (XDG), never in the run logs."""

import asyncio

import pytest

import main
from core.chunking import chunk_document
from core.document import Document
from ui.app import EmendatioApp
from ui.looks import LookError
from ui.settings import (SettingsScreen, load_user_settings, save_user_settings,
                         ui_preferences, user_settings_path, view_options)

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
        await pilot.click("#look-linear")
        await pilot.pause()
        await pilot.press("S")                                       # Caps Lock too
        await pilot.pause()
        assert not isinstance(app.screen, SettingsScreen)
        assert app.look.name == "linear"
        assert load_user_settings()[0] == {"ui": {"look": "linear", "mode": "dark",
                                                  "line_numbers": True, "summary": "tree",
                                                  "editor": "auto"}}
    run(check)


def test_settings_are_in_the_command_palette(xdg):
    async def check(app, pilot):
        titles = [command.title for command in app.get_system_commands(app.screen)]
        assert "Settings" in titles
    run(check)


def test_view_options_in_the_dialog(xdg):
    async def check(app, pilot):
        await pilot.press("o")
        await pilot.pause()
        await pilot.click("#summary-list")
        await pilot.click("#numbers-off")
        await pilot.pause()
        assert (app.line_numbers, app.summary_style) == (False, "list")      # live preview
        assert app.query_one("#text").columns[0] == 0
        await pilot.press("c")
        await pilot.pause()
        assert (app.line_numbers, app.summary_style) == (True, "tree")
        assert app.query_one("#text").columns[0] > 0
        assert not user_settings_path().exists()
    run(check)


def test_view_keys_are_kept_with_the_other_settings(xdg):
    save_user_settings("studio", "light", provider="gemini", model="g-1")

    async def check(app, pilot):
        await pilot.press("G")                                       # Caps Lock too
        assert load_user_settings()[0]["ui"]["line_numbers"] is False
        await pilot.press("t")
        await pilot.pause()
        assert (app.line_numbers, app.summary_style) == (False, "list")
        assert load_user_settings()[0] == {
            "ui": {"look": "studio", "mode": "light", "line_numbers": False,
                   "summary": "list"},
            "llm": {"provider": "gemini", "model": "g-1"}}            # nothing lost
    run(check)
    config = {"ui": {"line_numbers": True, "summary": "tree"}}
    assert main.choose_view(config) == (False, "list", "auto")       # used at the next start


def test_the_tree_is_the_default_summary(xdg):
    """Chosen by Luca (D-75); the list stays available."""
    config = main.load_config("config/default.toml")
    assert config["ui"]["summary"] == "tree" and main.choose_view(config)[1] == "tree"


def test_wrong_view_values_give_the_defaults(xdg):
    assert view_options({"summary": "circle", "line_numbers": "maybe"}) == (True, "tree")
    assert view_options({}) == (True, "tree")
    assert view_options({"summary": " List "}) == (True, "list")
