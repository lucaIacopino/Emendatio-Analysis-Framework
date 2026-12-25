"""Small dialogs: write a correction by hand, choose between a few actions."""

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label


class EditScreen(ModalScreen[str | None]):
    """Small dialog to write a replacement by hand (command 'edit')."""

    DEFAULT_CSS = """
    EditScreen { align: center middle; }
    #edit-box { width: 70%; height: auto; border: round $accent; padding: 1 2;
                background: $surface; }
    """
    BINDINGS = [("escape", "cancel", "Cancel")]

    def __init__(self, original: str, proposal: str):
        super().__init__()
        self.original, self.proposal = original, proposal

    def compose(self) -> ComposeResult:
        with Vertical(id="edit-box"):
            yield Label(Text(f"Original:  {self.original}"))
            yield Label("Replace with (Enter to confirm, Esc to cancel):")
            yield Input(value=self.proposal, id="edit-input")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceScreen(ModalScreen[str]):
    """Small dialog with a message and a few choices, by key or by mouse (U5).

    `choices` = [(key, label)]; the dialog returns the key of the choice, or
    "cancel" with Esc. Keys work in lower and upper case.
    """

    DEFAULT_CSS = """
    ChoiceScreen { align: center middle; }
    #choice-box { width: 76; max-width: 95%; height: auto; border: round $warning;
                  padding: 1 2; background: $surface; }
    #choice-box Label { width: 100%; }               /* long lines wrap, never cut */
    #choice-buttons { height: auto; margin-top: 1; }
    #choice-buttons Button { margin-right: 2; }
    """
    BINDINGS = [("escape", "choose('cancel')", "Cancel")]

    def __init__(self, title: str, message: str, choices: list[tuple[str, str]]):
        super().__init__()
        self.title_text, self.message, self.choices = title, message, choices

    def compose(self) -> ComposeResult:
        with Vertical(id="choice-box"):
            yield Label(Text(self.title_text, style="bold"))
            yield Label(Text(self.message))
            with Horizontal(id="choice-buttons"):
                for key, label in self.choices:
                    yield Button(f"{label} ({key})", id=f"choice-{key}", compact=True)

    def on_key(self, event) -> None:
        key = event.key.lower()
        if key in {k for k, _ in self.choices}:
            event.stop()
            self.dismiss(key)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()                                 # not a command of the app
        self.dismiss(event.button.id.removeprefix("choice-"))

    def action_choose(self, key: str) -> None:
        self.dismiss(key)
