"""The commands of the app: keys, menus and bottom bar from one table (D-67, D-74).

Every command is an action of the app (`action_<name>`), with one key; the menu
bar, the bottom bar and the key bindings are built from here, so they cannot
disagree. Letters work in lower and upper case (Caps Lock, D-46).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    action: str             # Textual action, e.g. "accept" or "section(1)"
    label: str              # in the menus
    key: str = ""           # Textual names of the keys, separated by commas
    short: str = ""         # in the bottom bar


COMMANDS = {command.action: command for command in [
    # File
    Command("save", "Save", "s", "save"),
    Command("quit", "Quit", "q", "quit"),
    # Edit
    Command("undo", "Undo", "u", "undo"),
    Command("editor", "Open in external editor…", "x", "editor"),
    # Review
    Command("accept", "Accept", "a", "accept"),
    Command("ignore", "Ignore", "i", "ignore"),
    Command("edit", "Edit suggestion…", "e", "edit"),
    Command("revert", "Revert decision", "r", "revert"),
    Command("goto_blocker", "Go to the blocking suggestion", "b", "blocking one"),
    Command("next", "Next to decide", "n", "next open"),
    Command("previous", "Previous to decide", "p"),
    Command("step(1)", "Next error", "right,l"),
    Command("step(-1)", "Previous error", "left,h"),
    Command("section(1)", "Next section", "down,j"),
    Command("section(-1)", "Previous section", "up,k"),
    # View
    Command("toggle_numbers", "Line numbers", "g"),
    Command("summary_style('tree')", "Error summary: tree"),
    Command("summary_style('list')", "Error summary: list"),
    Command("toggle_summary_style", "Switch tree / list", "t"),
    # (some terminals and desktops keep Ctrl+arrows for themselves: the menu always works)
    Command("chapter(1)", "Next chapter", "ctrl+down"),
    Command("chapter(-1)", "Previous chapter", "ctrl+up"),
    # Analysis: one application, two modes (D-65)
    Command("mode('chunk')", "Chunk mode"),
    Command("mode('document')", "Document mode (not available yet)"),
    Command("reanalyze", "Re-analyze what changed", "ctrl+r", "re-analyze"),
    # Settings, Help
    Command("settings", "Settings…", "o", "settings"),
    Command("help", "Keys and colours", "question_mark,f1", "help"),
    Command("menu", "Menu", "m,f10", "menu"),
]}

SEPARATOR = None
MENUS: list[tuple[str, list[str | None]]] = [
    ("File", ["save", SEPARATOR, "quit"]),
    ("Edit", ["undo", SEPARATOR, "editor"]),
    ("Review", ["accept", "ignore", "edit", "revert", "goto_blocker", SEPARATOR,
                "next", "previous", "step(1)", "step(-1)", "section(1)", "section(-1)"]),
    ("View", ["toggle_numbers", SEPARATOR, "summary_style('tree')", "summary_style('list')",
              "toggle_summary_style", SEPARATOR, "chapter(1)", "chapter(-1)"]),
    ("Analysis", ["reanalyze", SEPARATOR, "mode('chunk')", "mode('document')"]),
    ("Settings", ["settings"]),
    ("Help", ["help"]),
]

KEY_NAMES = {"right": "→", "left": "←", "down": "↓", "up": "↑", "question_mark": "?",
             "f1": "F1", "f10": "F10"}


def key_variants(keys: str) -> str:
    """Letters in lower and upper case (Caps Lock, D-46); other keys as they are."""
    return ",".join(f"{key},{key.upper()}" if len(key) == 1 else key for key in keys.split(","))


def key_name(key: str, ctrl: str) -> str:
    """One key as it is shown to the user; `ctrl` is how the Ctrl key is written."""
    plain = key.removeprefix("ctrl+")
    return ("" if plain == key else ctrl) + KEY_NAMES.get(plain, plain)


def key_label(keys: str) -> str:
    """The first key of a command, short: ctrl+r -> ^r, ctrl+down -> ^↓."""
    return key_name(keys.split(",")[0], ctrl="^")
