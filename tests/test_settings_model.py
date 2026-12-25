"""D-54/D-55 in the interface: provider, model and API key from Settings, and the
hints when an analysis stops for a key or a quota. Private XDG_CONFIG_HOME."""

import asyncio
import stat

import pytest
from textual.widgets import Input, Label, Select

import ui.settings as settings_module
from core.chunking import chunk_document
from core.document import Document
from llm.analyze import ProviderError
from llm.config import load_config
from llm.keys import find_api_key, keys_path
from llm.providers import select_provider
from llm.schema import AnalysisResult
from tests.ui_helpers import side_text
from ui.app import EmendatioApp
from ui.settings import KeyScreen, SettingsScreen, load_user_settings

TEXT = "First paragraph of the text.\n\nSecond paragraph here.\n"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return tmp_path


def make_app(analyzer=None):
    config = load_config("config/default.toml")
    config["document"]["language"] = "English"
    select_provider(config)
    document = Document(TEXT, chunk_document(TEXT, 1, 200))
    return EmendatioApp(document, "md", "t.md", "ollama: qwen3.5:9b · English",
                        analyzer=analyzer, config=config)


def run(test, analyzer=None):
    async def go():
        app = make_app(analyzer)
        async with app.run_test(size=(120, 50)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            await test(app, pilot)
    asyncio.run(go())


async def open_settings(app, pilot):
    await pilot.press("o")
    await pilot.pause()
    assert isinstance(app.screen, SettingsScreen)
    return app.screen


def test_choose_provider_and_save(home):
    async def check(app, pilot):
        screen = await open_settings(app, pilot)
        await pilot.click("#provider-ollama-openai")
        await pilot.pause()
        assert screen.query_one("#model-input", Input).value == "qwen3.5:9b"
        assert "no key needed" in str(screen.query_one("#key-status", Label).render())
        assert screen.query_one("#settings-set-key").disabled
        await pilot.click("#settings-save")
        await pilot.pause()
        assert not isinstance(app.screen, SettingsScreen)
        assert app.config["llm"]["provider"] == "ollama-openai"         # used from now on
        assert "ollama-openai: qwen3.5:9b" in app.sub_title
        saved = load_user_settings()[0]["llm"]
        assert saved == {"provider": "ollama-openai", "model": "qwen3.5:9b"}
    run(check)


def test_a_provider_without_model_cannot_be_saved(home):
    async def check(app, pilot):
        screen = await open_settings(app, pilot)
        await pilot.click("#provider-gemini")
        await pilot.pause()
        assert screen.query_one("#model-input", Input).value == ""
        assert "key missing" in str(screen.query_one("#key-status", Label).render())
        await pilot.click("#settings-save")
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)                   # stays open
        assert app.config["llm"]["provider"] == "ollama"                # nothing changed
    run(check)


def test_model_name_typed_by_the_user(home):
    async def check(app, pilot):
        screen = await open_settings(app, pilot)
        await pilot.click("#provider-gemini")
        await pilot.click("#model-input")
        await pilot.press("g", "-", "1")
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)
        await pilot.press("s")                     # typing in the field: not a command
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)
        assert screen.query_one("#model-input", Input).value == "g-1s"
        await pilot.click("#settings-save")
        await pilot.pause()
        assert app.config["llm"]["gemini"]["model"] == "g-1s"
        assert "gemini: g-1s" in app.sub_title
    run(check)


def test_cancel_changes_nothing(home):
    async def check(app, pilot):
        await open_settings(app, pilot)
        await pilot.click("#provider-ollama-openai")
        await pilot.press("escape")
        await pilot.pause()
        assert app.config["llm"]["provider"] == "ollama"
        assert load_user_settings()[0] == {}
    run(check)


def test_set_key_typed_and_hidden(home):
    async def check(app, pilot):
        screen = await open_settings(app, pilot)
        await pilot.click("#provider-gemini")
        await pilot.click("#settings-set-key")
        await pilot.pause()
        assert isinstance(app.screen, KeyScreen)
        assert app.screen.query_one("#key-input", Input).password       # never shown
        app.screen.query_one("#key-input", Input).value = "secret-123"
        await pilot.click("#key-save")
        await pilot.pause()
        assert isinstance(app.screen, SettingsScreen)
        assert find_api_key("gemini", app.config["llm"]["gemini"]) == ("secret-123", "file")
        assert stat.S_IMODE(keys_path().stat().st_mode) == 0o600
        assert "key saved" in str(screen.query_one("#key-status", Label).render())
        assert "secret-123" not in str(screen.query_one("#provider-gemini").render())
    run(check)


def test_set_key_from_a_file(home):
    key_file = home / "my_key.txt"
    key_file.write_text("from-file-456\n", encoding="utf-8")

    async def check(app, pilot):
        await open_settings(app, pilot)
        await pilot.click("#provider-openai")
        await pilot.click("#settings-set-key")
        await pilot.pause()
        app.screen.query_one("#key-file", Input).value = str(key_file)
        await pilot.click("#key-save")
        await pilot.pause()
        assert find_api_key("openai", {"api_key_env": "OPENAI_API_KEY_UNSET"}) == \
            ("from-file-456", "file")
    run(check)


def test_list_models_fills_the_choice(home, monkeypatch):
    monkeypatch.setattr(settings_module, "list_models", lambda config: ["m-a", "m-b"])

    async def check(app, pilot):
        screen = await open_settings(app, pilot)
        await pilot.click("#provider-ollama-openai")
        await pilot.click("#settings-list-models")
        await screen.workers.wait_for_complete()
        await pilot.pause()
        select = screen.query_one("#model-list", Select)
        select.value = "m-b"
        await pilot.pause()
        assert screen.query_one("#model-input", Input).value == "m-b"
    run(check)


def test_list_models_error_is_reported(home, monkeypatch):
    def fail(config):
        raise ProviderError("cannot reach 'ollama-openai'", "unreachable")
    monkeypatch.setattr(settings_module, "list_models", fail)

    async def check(app, pilot):
        screen = await open_settings(app, pilot)
        notes = []
        app.notify = lambda message, **kw: notes.append(message)
        await pilot.click("#settings-list-models")
        await screen.workers.wait_for_complete()
        await pilot.pause()
        assert any("Cannot list models" in n for n in notes)
        assert isinstance(app.screen, SettingsScreen)
    run(check)


# --- hints after a stop -------------------------------------------------------------
@pytest.mark.parametrize("kind, words", [
    ("auth", "API key in Settings (o)"),
    ("rate_limited", "wait a minute"),
    ("model_missing", "available model in Settings (o)"),
    ("unreachable", "Ollama started again"),
])
def test_stop_hint_depends_on_the_reason(home, kind, words):
    def analyzer(context, target):
        raise ProviderError("problem", kind)

    async def check(app, pilot):
        details = side_text(app)
        assert words in details and "Ctrl+R" in details
    run(check, analyzer=analyzer)


def test_switching_provider_is_used_by_the_next_analysis(home):
    seen = []

    def analyzer(context, target):
        seen.append(app_ref[0].config["llm"]["provider"])
        return AnalysisResult(has_errors=False, suggestions=[]), []
    app_ref = []

    async def go():
        app = make_app(analyzer)
        app_ref.append(app)
        async with app.run_test(size=(120, 50)) as pilot:
            await app.workers.wait_for_complete()
            app.set_provider("ollama-openai", "qwen3.5:9b")
            for chunk in app.document.chunks:
                chunk.stale = True
            await pilot.press("ctrl+r")
            await app.workers.wait_for_complete()
            await pilot.pause()
    asyncio.run(go())
    assert seen[:2] == ["ollama", "ollama"] and seen[2:] == ["ollama-openai", "ollama-openai"]
