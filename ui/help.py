"""Help dialog: every key and the meaning of the colours."""

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Label

from ui.commands import COMMANDS, KEY_NAMES, MENUS
from ui.looks import HIGHLIGHT


def _keys(keys: str) -> str:
    return " ".join(KEY_NAMES.get(k, k.replace("ctrl+", "Ctrl+")) for k in keys.split(","))


class HelpScreen(ModalScreen[None]):
    DEFAULT_CSS = """
    HelpScreen { align: center middle; }
    #help-box { width: 72; max-width: 95%; height: auto; max-height: 95%;
                border: round $accent; padding: 1 2; background: $surface; }
    #help-box Label { width: 100%; }
    """
    BINDINGS = [("escape,question_mark,f1,enter,q,Q", "close", "Close")]

    def __init__(self, mode: str):
        super().__init__()
        self.mode = mode

    def content(self) -> Text:
        text = Text()
        for title, actions in MENUS:
            text.append(f"{title}\n", "bold")
            for action in actions:
                if action and COMMANDS[action].key:
                    command = COMMANDS[action]
                    text.append(f"  {_keys(command.key):<10}{command.label.rstrip('…')}\n")
        text.append("Everywhere\n", "bold")
        text.append("  m F10     open the menus (← → other menu, Enter choose, Esc close)\n"
                    "  PgUp PgDn scroll without changing the current error\n"
                    "  mouse     click words, suggestions, summary rows, commands, line\n")
        text.append("Colours\n", "bold")
        for name, meaning in [
                ("current_original", "current error: the original words"),
                ("current_applied", "current error: the new words, already applied"),
                ("current_kept", "current error: ignored"),
                ("pending", "still to decide"),
                ("applied", "changed by an accepted suggestion"),
                ("kept", "ignored: kept as written")]:
            text.append("  ")
            text.append(" words ", Style.parse(HIGHLIGHT[self.mode][name]))
            text.append(f"  {meaning}\n")
        return text

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="help-box"):
            yield Label(self.content(), id="help-text")
            yield Label("Esc closes", markup=False)

    def action_close(self) -> None:
        self.dismiss(None)
