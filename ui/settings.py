"""User settings chosen inside the app: look and mode (C-09, D-52), view options
(D-75), provider, model and API keys (D-54, D-55).

They are saved per user, in $XDG_CONFIG_HOME/emendatio/settings.toml
(default ~/.config/emendatio/settings.toml), and read after
config/default.toml, overriding only [ui]. Preferences stay out of the
repository configuration, whose values are experiment parameters written
in every run log (D-22): the look never affects reproducibility.
"""

import json
import tomllib
from pathlib import Path

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, RadioButton, RadioSet, Select

from core.userdir import user_config_dir
from llm.analyze import ProviderError, list_models
from llm.keys import find_api_key, keys_path, needs_key, save_api_key
from llm.providers import ProviderConfigError, profile_names
from ui.editor import AUTO, EDITORS, is_installed, resolve_editor
from ui.looks import LOOKS, MODES
from ui.summary import SUMMARY_STYLES

# The only [ui] keys a user may override, with the type of their value.
USER_KEYS = {"look": str, "mode": str, "line_numbers": bool, "summary": str, "editor": str}


def user_settings_path() -> Path:
    """Per-user settings file (XDG Base Directory convention)."""
    return user_config_dir() / "settings.toml"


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
    merged.update({key: user[key] for key, kind in USER_KEYS.items()
                   if isinstance(user.get(key), kind)})
    return merged


def editor_option(ui: dict) -> str:
    """External editor from [ui]: a supported name, or "auto" ($VISUAL, $EDITOR, nano)."""
    name = str(ui.get("editor", "")).strip().lower()
    return name if name in EDITORS else AUTO


def view_options(ui: dict) -> tuple[bool, str]:
    """Line numbers and presentation of the summary from [ui]; an unknown value
    gives the default (they are only preferences: the app always starts)."""
    summary = str(ui.get("summary", "")).strip().lower()
    return ui.get("line_numbers", True) is not False, \
        summary if summary in SUMMARY_STYLES else SUMMARY_STYLES[0]


def update_user_settings(changes: dict[str, dict], path: Path | None = None) -> Path:
    """Change some values of the user settings file and keep all the others.

    `changes` = {table: {key: value}}. An unreadable file is replaced: it was
    already ignored, with a warning, when the app started.
    """
    path = path or user_settings_path()
    settings, _ = load_user_settings(path)
    for table, values in changes.items():
        settings[table] = {**settings.get(table, {}), **values}
    lines = ["# Emendatio user settings (written by the app, Settings: o)"]
    for table, values in settings.items():
        if isinstance(values, dict):
            # json.dumps of a plain string, number or boolean is also valid TOML
            lines += [f"[{table}]"] + [f"{key} = {json.dumps(value, ensure_ascii=False)}"
                                       for key, value in values.items()] + [""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def save_user_settings(look: str, mode: str, path: Path | None = None,
                       provider: str | None = None, model: str | None = None,
                       **view) -> Path:
    """Save what is chosen in the Settings dialog.

    [ui] holds the preferences (D-52, D-75); [llm] provider/model are the model
    chosen in the app (D-55). Keys are never written here (keys.toml, D-54).
    """
    changes = {"ui": {"look": look, "mode": mode, **view}}
    if provider:
        changes["llm"] = {"provider": provider, "model": model or ""}
    return update_user_settings(changes, path)


def save_view_settings(line_numbers: bool, summary: str) -> str | None:
    """Keep the options changed from the View menu; returns the problem, if any."""
    try:
        update_user_settings({"ui": {"line_numbers": line_numbers, "summary": summary}})
    except OSError as error:
        return f"Could not save the settings: {error}"
    return None


def key_status(name: str, profile: dict) -> str:
    """Where the key of a profile is, for the user (never the key itself)."""
    _, where = find_api_key(name, profile)
    return {"not needed": "no key needed", "missing": "key missing",
            "file": "key saved"}.get(where, f"key from {where.removeprefix('env:')}")


class KeyScreen(ModalScreen[bool]):
    """Enter an API key (hidden) or the path of a file that contains it (D-54)."""

    DEFAULT_CSS = """
    KeyScreen { align: center middle; }
    #key-box { width: 72; max-width: 95%; height: auto; border: round $warning;
               padding: 1 2; background: $surface; }
    #key-box Input { margin-bottom: 1; }
    #key-box Label { width: 100%; }                  /* long lines wrap, never cut */
    #key-buttons { height: auto; }
    #key-buttons Button { margin-right: 2; }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, provider: str, variable: str):
        super().__init__()
        self.provider, self.variable = provider, variable

    def compose(self) -> ComposeResult:
        with Vertical(id="key-box"):
            yield Label(f"[b]API key for {self.provider}[/b]")
            yield Label("Paste the key (it stays hidden):")
            yield Input(password=True, id="key-input")
            yield Label("…or the path of a file that contains it:")
            yield Input(placeholder="e.g. ~/Downloads/gemini_key.txt", id="key-file")
            yield Label(f"[dim]Saved in {keys_path()} (readable only by you). "
                        f"The variable {self.variable}, if set, wins.[/dim]")
            with Horizontal(id="key-buttons"):
                yield Button("Save", id="key-save", compact=True)
                yield Button("Cancel (Esc)", id="key-cancel", compact=True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "key-save":
            self.action_save()
        else:
            self.action_cancel()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_save()

    def action_save(self) -> None:
        key = self.query_one("#key-input", Input).value.strip()
        file_path = self.query_one("#key-file", Input).value.strip()
        if not key and file_path:
            try:
                key = Path(file_path).expanduser().read_text(encoding="utf-8").strip()
            except OSError as error:
                self.app.notify(f"Cannot read {file_path}: {error.strerror}",
                                severity="error", timeout=6)
                return
        if not key:
            self.app.notify("No key entered.", severity="warning", timeout=3)
            return
        try:
            save_api_key(self.provider, key)
        except OSError as error:
            self.app.notify(f"Could not save the key: {error}", severity="error", timeout=8)
            return
        self.app.notify(f"Key for {self.provider} saved.", timeout=4)
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class SettingsScreen(ModalScreen[bool]):
    """Look and view options with a live preview; Save keeps them, Cancel restores."""

    DEFAULT_CSS = """
    SettingsScreen { align: center middle; }
    #settings-box { width: 80; max-width: 95%; height: auto; max-height: 95%;
                    border: round $accent; padding: 1 2; background: $surface; }
    #settings-box RadioSet { width: 100%; margin-bottom: 1; }
    #settings-box > Label { width: 100%; }
    #settings-box .row { height: auto; margin-bottom: 1; }
    #settings-box .row Label { padding: 0 1 0 0; }
    #settings-box .choice { width: 1fr; height: auto; }
    #settings-box .choice RadioSet { margin-bottom: 0; }
    #model-input { width: 1fr; }
    #model-list { width: 100%; margin-bottom: 1; }
    #settings-buttons { height: auto; }
    #settings-buttons Button, .row Button { margin-right: 2; }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self):
        super().__init__()
        self.before = None             # what to restore on Cancel

    def compose(self) -> ComposeResult:
        app = self.app
        self.before = (app.look.name, app.mode, app.line_numbers, app.summary_style)
        with VerticalScroll(id="settings-box"):
            yield Label("[b]Settings[/b] · changes are shown at once")
            yield Label("Look")
            with RadioSet(id="look-set"):
                for name, look in LOOKS.items():
                    yield RadioButton(f"{name:<7} {look.description}", name=name,
                                      id=f"look-{name}", value=name == app.look.name)
            with Horizontal(classes="row"):
                yield from self.compose_choice("Mode", "mode", MODES, app.mode)
                yield from self.compose_choice("Error summary", "summary", SUMMARY_STYLES,
                                               app.summary_style)
                yield from self.compose_choice("Line numbers", "numbers", ("on", "off"),
                                               "on" if app.line_numbers else "off")
                labels = {name: name if is_installed(name) else f"{name} (missing)"
                          for name in EDITORS}
                labels[AUTO] = f"auto ({resolve_editor(AUTO)})"     # what it means here
                yield from self.compose_choice("Editor (x)", "editor", (AUTO, *EDITORS),
                                               app.editor, labels)
            if app.config is not None:
                yield from self.compose_model()
            yield Label(f"[dim]Save writes {user_settings_path()}[/dim]")
            with Horizontal(id="settings-buttons"):
                yield Button("Save (s)", id="settings-save", compact=True)
                yield Button("Cancel (c)", id="settings-cancel", compact=True)

    @staticmethod
    def compose_choice(title: str, name: str, values, current: str,
                       labels: dict[str, str] | None = None) -> ComposeResult:
        """A titled group of radio buttons: #<name>-set, #<name>-<value>."""
        with Vertical(classes="choice"):
            yield Label(title)
            with RadioSet(id=f"{name}-set"):
                for value in values:
                    yield RadioButton((labels or {}).get(value, value), name=value,
                                      id=f"{name}-{value}",
                                      value=value == current)

    def chosen(self, name: str) -> str:
        return self.query_one(f"#{name}-set", RadioSet).pressed_button.name

    # --- model section (D-55) ---------------------------------------------------
    def compose_model(self) -> ComposeResult:
        llm = self.app.config["llm"]
        current = llm["provider"]
        yield Label("Model (applied with Save; the next chunks use it)")
        with RadioSet(id="provider-set"):
            for name in profile_names(self.app.config):
                profile = llm[name]
                label = f"{name:<14} {profile.get('model') or '(no model)':<20} " \
                        f"{key_status(name, profile)}"
                yield RadioButton(label, name=name, id=f"provider-{name}",
                                  value=name == current)
        with Horizontal(classes="row"):
            yield Label("Model name:")
            yield Input(value=llm[current].get("model", ""), id="model-input")
            yield Button("List models", id="settings-list-models", compact=True)
        yield Select([], prompt="(models of the provider: press List models)",
                     id="model-list")
        with Horizontal(classes="row"):
            yield Label("", id="key-status")
            yield Button("Set key…", id="settings-set-key", compact=True)

    def on_mount(self) -> None:
        if self.app.config is not None:
            self.show_provider(self.app.config["llm"]["provider"], keep_model=True)

    def show_provider(self, name: str, keep_model: bool = False) -> None:
        """Model field, model list and key status for the provider just chosen."""
        profile = self.app.config["llm"][name]
        if not keep_model:
            self.query_one("#model-input", Input).value = profile.get("model", "")
        self.query_one("#model-list", Select).set_options([])
        self.query_one("#key-status", Label).update(f"{name}: {key_status(name, profile)}")
        self.query_one("#settings-set-key", Button).disabled = not needs_key(profile)

    @work(thread=True, exclusive=True, group="models")
    def fetch_models(self, name: str) -> None:
        """Ask the provider for its models (network: in a thread, the UI stays free)."""
        config = {**self.app.config, "llm": {**self.app.config["llm"], "provider": name}}
        try:
            models = list_models(config)
        except ProviderError as error:
            self.app.call_from_thread(self.app.notify, f"Cannot list models: {error}",
                                      severity="error", timeout=10)
            return
        self.app.call_from_thread(self.show_models, models)

    def show_models(self, models: list[str]) -> None:
        self.query_one("#model-list", Select).set_options([(m, m) for m in models])
        self.app.notify(f"{len(models)} models: choose one in the list.", timeout=3)

    def on_select_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str):
            self.query_one("#model-input", Input).value = event.value

    def key_saved(self, saved: bool | None) -> None:
        if saved:
            self.refresh_provider_labels()
            self.show_provider(self.chosen("provider"), keep_model=True)

    def refresh_provider_labels(self) -> None:
        llm = self.app.config["llm"]
        for name in profile_names(self.app.config):
            self.query_one(f"#provider-{name}", RadioButton).label = \
                f"{name:<14} {llm[name].get('model') or '(no model)':<20} " \
                f"{key_status(name, llm[name])}"

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        """Live preview of look and view; the provider only updates its fields."""
        if event.radio_set.id == "provider-set":
            self.show_provider(event.pressed.name)
            return
        if event.radio_set.id in ("look-set", "mode-set"):
            self.app.apply_look(self.chosen("look"), self.chosen("mode"))
        elif event.radio_set.id in ("numbers-set", "summary-set"):
            self.app.set_view(self.chosen("numbers") == "on", self.chosen("summary"))

    def on_key(self, event) -> None:
        if isinstance(self.focused, Input):
            return                                   # typing a model name, not a command
        if event.key.lower() == "s":
            event.stop()
            self.action_save()
        elif event.key.lower() == "c":
            event.stop()
            self.action_cancel()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()                                 # not a command of the app
        button = event.button.id
        if button == "settings-save":
            self.action_save()
        elif button == "settings-list-models":
            self.fetch_models(self.chosen("provider"))
        elif button == "settings-set-key":
            name = self.chosen("provider")
            variable = self.app.config["llm"][name].get("api_key_env", "")
            self.app.push_screen(KeyScreen(name, variable), self.key_saved)
        else:
            self.action_cancel()

    def action_save(self) -> None:
        provider = model = None
        if self.app.config is not None:
            provider = self.chosen("provider")
            model = self.query_one("#model-input", Input).value.strip()
            try:
                self.app.set_provider(provider, model)
            except ProviderConfigError as error:
                self.app.notify(str(error), severity="error", timeout=8)
                return                               # the dialog stays open
            profile = self.app.config["llm"][provider]
            if find_api_key(provider, profile)[0] is None:
                self.app.notify(f"No API key for {provider} yet: use Set key…, "
                                "or the analysis will stop.", severity="warning", timeout=8)
        try:
            path = save_user_settings(self.app.look.name, self.app.mode,
                                      provider=provider, model=model,
                                      line_numbers=self.app.line_numbers,
                                      summary=self.app.summary_style,
                                      editor=self.chosen("editor"))
        except OSError as error:
            self.app.notify(f"Could not save the settings: {error}", severity="error",
                            timeout=8)
            return
        self.app.editor = self.chosen("editor")
        self.app.notify(f"Settings saved in {path}.", timeout=4)
        self.dismiss(True)

    def action_cancel(self) -> None:
        look, mode, line_numbers, summary = self.before
        self.app.apply_look(look, mode)
        self.app.set_view(line_numbers, summary)
        self.dismiss(False)
