"""Shared by all tests."""

import pytest


@pytest.fixture(autouse=True)
def private_user_folder(tmp_path_factory, monkeypatch):
    """No test may read or write the real ~/.config/emendatio: the View keys save
    the settings at once, and the user's providers and keys are there too."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))


@pytest.fixture(autouse=True)
def no_real_ollama_in_the_run_logs(monkeypatch):
    """Same results with and without an Ollama running on this computer (D-85)."""
    monkeypatch.setattr("evaluation.runlog.model_identity",
                        lambda config: {"ollama_version": "unknown", "model_digest": "unknown"})
