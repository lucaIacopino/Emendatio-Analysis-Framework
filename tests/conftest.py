"""Shared by all tests."""

import pytest


@pytest.fixture(autouse=True)
def private_user_folder(tmp_path_factory, monkeypatch):
    """No test may read or write the real ~/.config/emendatio: the View keys save
    the settings at once, and the user's providers and keys are there too."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg")))
