"""User settings: look and mode chosen inside the app (C-09, D-52).

They are saved per user, in $XDG_CONFIG_HOME/emendatio/settings.toml
(default ~/.config/emendatio/settings.toml), and read after
config/default.toml, overriding only [ui]. Preferences stay out of the
repository configuration, whose values are experiment parameters written
in every run log (D-22): the look never affects reproducibility.
"""

import json
import os
import tomllib
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, RadioButton, RadioSet

from ui.looks import LOOKS, MODES

USER_KEYS = ("look", "mode")          # the only keys a user may override


def user_settings_path() -> Path:
    """Per-user settings file (XDG Base Directory convention)."""
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "emendatio" / "settings.toml"


def load_user_settings(path: Path | None = None) -> tuple[dict, str | None]:
    """Read the user settings: (settings, warning). A missing file is normal;
    an unreadable one is ignored with a warning (the app must still start)."""
    path = path or user_settings_path()
    if not path.is_file():
        return {}, None
    try:
        with open(path, "rb") as f:
            return tomllib.load(f), None
    except (OSError, tomllib.TOMLDecodeError) as error:
        return {}, f"ignored {path}: {error}"


def ui_preferences(config: dict, settings: dict) -> dict:
    """[ui] of the configuration with the user's choices on top.

    The configuration itself is not changed: it is copied into every run log,
    and the user's preferences do not belong to the experiment data.
    """
    merged = dict(config.get("ui", {}))
    user = settings.get("ui", {})
    merged.update({key: user[key] for key in USER_KEYS if isinstance(user.get(key), str)})
    return merged


def save_user_settings(look: str, mode: str, path: Path | None = None) -> Path:
    """Write the user settings file (creating its folder)."""
    path = path or user_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # json.dumps of a plain string is also a valid TOML string
    path.write_text("# Emendatio user settings (written by the app, Settings: o)\n"
                    f"[ui]\nlook = {json.dumps(look)}\nmode = {json.dumps(mode)}\n",
                    encoding="utf-8")
    return path


class SettingsScreen(ModalScreen[bool]):
    """Choose look and mode with a live preview; Save keeps it, Cancel restores."""

    DEFAULT_CSS = """
    SettingsScreen { align: center middle; }
    #settings-box { width: 76; max-width: 95%; height: auto; border: round $accent;
                    padding: 1 2; background: $surface; }
    #settings-box RadioSet { width: 100%; margin-bottom: 1; }
    #settings-buttons { height: auto; }
    #settings-buttons Button { margin-right: 2; }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self):
        super().__init__()
        self.before = None             # (look, mode) to restore on Cancel

    def compose(self) -> ComposeResult:
        app = self.app
        self.before = (app.look.name, app.mode)
        with Vertical(id="settings-box"):
            yield Label("[b]Settings[/b] · changes are shown at once")
            yield Label("Look")
            with RadioSet(id="look-set"):
                for name, look in LOOKS.items():
                    yield RadioButton(f"{name:<7} {look.description}", name=name,
                                      id=f"look-{name}", value=name == app.look.name)
            yield Label("Mode")
            with RadioSet(id="mode-set"):
                for mode in MODES:
                    yield RadioButton(mode, name=mode, id=f"mode-{mode}",
                                      value=mode == app.mode)
            yield Label(f"[dim]Save writes {user_settings_path()}[/dim]")
            with Horizontal(id="settings-buttons"):
                yield Button("Save (s)", id="settings-save", compact=True)
                yield Button("Cancel (c)", id="settings-cancel", compact=True)

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        """Live preview of the new choice."""
        look = self.query_one("#look-set", RadioSet).pressed_button.name
        mode = self.query_one("#mode-set", RadioSet).pressed_button.name
        self.app.apply_look(look, mode)

    def on_key(self, event) -> None:
        if event.key.lower() == "s":
            event.stop()
            self.action_save()
        elif event.key.lower() == "c":
            event.stop()
            self.action_cancel()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()                                 # not a toolbar button of the app
        if event.button.id == "settings-save":
            self.action_save()
        else:
            self.action_cancel()

    def action_save(self) -> None:
        try:
            path = save_user_settings(self.app.look.name, self.app.mode)
        except OSError as error:
            self.app.notify(f"Could not save the settings: {error}", severity="error",
                            timeout=8)
            return
        self.app.notify(f"Settings saved in {path}.", timeout=4)
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.app.apply_look(*self.before)
        self.dismiss(False)
