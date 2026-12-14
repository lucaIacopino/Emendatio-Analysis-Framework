"""D-54/D-55: API keys (env -> per-user file) and provider profiles / selection.
Every test uses a private XDG_CONFIG_HOME: the real ~/.config is never touched."""

import argparse
import json
import stat

import pytest

import main
from evaluation.runlog import RunLogger
from llm.config import load_config
from llm.keys import find_api_key, keys_path, save_api_key
from llm.providers import (ProviderConfigError, current_profile, load_user_profiles,
                           profile_names, select_provider)
from ui.settings import user_settings_path

GEMINI = {"api_key_env": "GEMINI_API_KEY"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return tmp_path


def config():
    return load_config("config/default.toml")


def read_records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def args(**values):
    return argparse.Namespace(**{"provider": None, "model": None, **values})


# --- keys ----------------------------------------------------------------------------
def test_key_lookup_order(home, monkeypatch):
    assert find_api_key("gemini", GEMINI) == (None, "missing")
    save_api_key("gemini", "from-file")
    assert find_api_key("gemini", GEMINI) == ("from-file", "file")
    monkeypatch.setenv("GEMINI_API_KEY", "from-env")
    assert find_api_key("gemini", GEMINI) == ("from-env", "env:GEMINI_API_KEY")   # env first


def test_no_key_needed_for_local_servers(home):
    assert find_api_key("ollama-openai", {"api_key_env": ""}) == ("", "not needed")
    assert find_api_key("ollama", {}) == ("", "not needed")


def test_keys_file_is_private_and_keeps_other_keys(home):
    save_api_key("gemini", "k1")
    save_api_key("openai", "k2")
    path = keys_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600          # readable only by the owner
    assert find_api_key("gemini", GEMINI)[0] == "k1"
    assert find_api_key("openai", {"api_key_env": "OPENAI_API_KEY_UNSET"})[0] == "k2"


# --- profiles ------------------------------------------------------------------------
def test_built_in_profiles_and_default():
    c = config()
    assert profile_names(c) == ["ollama", "ollama-openai", "gemini", "openai"]
    select_provider(c)
    assert current_profile(c)[0] == "ollama"                    # Ollama stays the default


def test_selection_errors_say_what_to_do():
    with pytest.raises(ProviderConfigError, match="Available: ollama"):
        select_provider(config(), "grok")
    with pytest.raises(ProviderConfigError, match="--list-models"):
        select_provider(config(), "gemini")                     # no model chosen yet
    select_provider(config(), "gemini", require_model=False)    # fine for --list-models
    c = config()
    c["llm"]["gemini"]["structured"] = "xml"
    with pytest.raises(ProviderConfigError, match="structured"):
        select_provider(c, "gemini", "m")


def test_a_new_provider_is_only_data(home):
    """E.g. a provider that does not exist today: a profile, no code."""
    (home / "emendatio").mkdir()
    (home / "emendatio" / "providers.toml").write_text(
        '[newai]\nbase_url = "https://api.newai.example/v1"\n'
        'api_key_env = "NEWAI_API_KEY"\nmodel = "newai-large"\n', encoding="utf-8")
    c = config()
    assert load_user_profiles(c) is None
    select_provider(c, "NewAI")
    name, profile = current_profile(c)
    assert name == "newai" and profile["adapter"] == "openai_compatible"


def test_broken_user_profiles_only_warn(home):
    (home / "emendatio").mkdir()
    (home / "emendatio" / "providers.toml").write_text("[broken", encoding="utf-8")
    assert "ignored" in load_user_profiles(config())


# --- main: priority default < Settings < command line ----------------------------------
def test_command_line_beats_settings_beats_default(home):
    user_settings_path().parent.mkdir(parents=True)
    user_settings_path().write_text('[llm]\nprovider = "gemini"\nmodel = "g-1"\n',
                                    encoding="utf-8")
    c = config()
    main.choose_provider(c, args())
    assert current_profile(c)[0] == "gemini" and current_profile(c)[1]["model"] == "g-1"
    c = config()
    main.choose_provider(c, args(provider="ollama"))
    assert current_profile(c) == ("ollama", c["llm"]["ollama"])
    assert c["llm"]["ollama"]["model"] == "qwen3.5:9b"         # Settings' model not reused
    c = config()
    main.choose_provider(c, args(model="g-2"))
    assert current_profile(c)[1]["model"] == "g-2"


def test_missing_key_outside_a_terminal_is_a_clear_error(home, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    c = config()
    select_provider(c, "gemini", "g-1")
    assert main.ensure_api_key(c) is False
    assert "Set GEMINI_API_KEY or add the key in Settings (o)" in capsys.readouterr().out


def test_provider_table_shows_where_keys_are(home, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-value-xyz")
    c = config()
    select_provider(c)
    table = main.format_provider_table(c)
    assert "* ollama" in table and "env:GEMINI_API_KEY" in table and "missing" in table
    assert "secret-value-xyz" not in table                      # never the key itself


def test_run_log_records_provider_and_model_but_no_key(home, tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-value-xyz")
    c = config()
    select_provider(c, "gemini", "g-1")
    logger = RunLogger(c, label="t", runs_dir=tmp_path / "runs")
    logger.log("", "Text.")
    [record] = read_records(logger.path)
    assert record["provider"] == "gemini" and record["model"] == "g-1"
    assert "secret-value-xyz" not in logger.path.read_text(encoding="utf-8")


def test_a_failed_choice_changes_nothing():
    """All or nothing: a choice that fails must leave the running provider as it was."""
    c = config()
    select_provider(c)
    with pytest.raises(ProviderConfigError):
        select_provider(c, "gemini")                     # no model
    with pytest.raises(ProviderConfigError):
        select_provider(c, "gemini", "")                 # empty model
    assert current_profile(c)[0] == "ollama"
    assert c["llm"]["gemini"]["model"] == ""
