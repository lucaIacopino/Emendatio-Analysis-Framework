"""Menu bar with drop-down menus, and the bottom bar with the commands available
now (D-67, D-74). Both work with the mouse and with the keyboard."""

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.screen import ModalScreen
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from ui.commands import COMMANDS, MENUS, key_label


class MenuTitle(Static):
    """The name of a menu in the bar."""

    def __init__(self, index: int, title: str):
        super().__init__(f" {title} ", id=f"menu-{index}", classes="menu-title", markup=False)
        self.index = index

    def on_click(self) -> None:
        self.app.open_menu(self.index)


class MenuBar(Horizontal):
    DEFAULT_CSS = """
    MenuBar { height: 1; }
    MenuBar .menu-title { width: auto; margin-right: 1; }
    """

    def compose(self) -> ComposeResult:
        for index, (title, _) in enumerate(MENUS):
            yield MenuTitle(index, title)


class MenuScreen(ModalScreen[tuple[str, str | int] | None]):
    """One open menu, under its title.

    Returns ("run", action), ("open", index of another menu) or None (closed).
    `states` = action -> (enabled, checked); checked is None if it is not a choice.
    """

    DEFAULT_CSS = """
    MenuScreen { background: transparent; }
    #menu-box { width: auto; height: auto; max-height: 90%; border: round $primary 60%;
                background: $panel; padding: 0; }
    """
    BINDINGS = [("escape", "close", "Close"), ("m,M,f10", "close", "Close"),
                ("left", "move(-1)", "Previous menu"), ("right", "move(1)", "Next menu")]

    def __init__(self, index: int, x: int, y: int,
                 states: dict[str, tuple[bool, bool | None]]):
        super().__init__()
        self.index, self.states = index, states
        self.at = (x, y)
        self.items = MENUS[index][1]

    def compose(self) -> ComposeResult:
        width = max(len(COMMANDS[a].label) for a in self.items if a) + 10
        options: list[Option | None] = []
        for action in self.items:
            if action is None:
                options.append(None)                    # a line between groups
                continue
            command = COMMANDS[action]
            enabled, checked = self.states.get(action, (True, None))
            mark = {None: "  ", True: "● ", False: "○ "}[checked]
            key = key_label(command.key) if command.key else ""
            text = Text(f" {mark}{command.label}".ljust(width - len(key) - 1))
            text.append(f"{key} ", "" if not enabled else "dim")
            options.append(Option(text, id=str(len(options)), disabled=not enabled))
        box = OptionList(*options, id="menu-box", markup=False)
        box.styles.width = width + 2
        box.styles.offset = self.at
        yield box

    def on_mount(self) -> None:
        box = self.query_one(OptionList)
        x = min(self.at[0], max(self.app.size.width - box.styles.width.value, 0))
        box.styles.offset = (int(x), self.at[1])
        box.focus()
        box.action_first()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.dismiss(("run", self.items[int(event.option.id)]))

    def on_key(self, event) -> None:
        """The key of an item works while its menu is open."""
        if len(event.key) > 1 and not event.key.startswith("ctrl+"):
            return                                      # arrows, Enter: the menu itself
        for action in self.items:
            if action and event.key.lower() in COMMANDS[action].key.split(",") \
                    and self.states.get(action, (True, None))[0]:
                event.stop()
                self.dismiss(("run", action))
                return

    def on_click(self, event) -> None:
        """A click outside closes the menu; on another title, opens that one."""
        if self.query_one("#menu-box").region.contains(event.screen_x, event.screen_y):
            return
        for title in self.app.query(MenuTitle):
            if title.region.contains(event.screen_x, event.screen_y):
                self.dismiss(None if title.index == self.index else ("open", title.index))
                return
        self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)

    def action_move(self, step: int) -> None:
        self.dismiss(("open", (self.index + step) % len(MENUS)))


class CommandBar(Static):
    """Bottom bar: the commands that can be used now, each clickable. On a narrow
    terminal it takes one more row instead of cutting commands."""

    DEFAULT_CSS = """
    CommandBar { height: auto; padding: 0 1; }
    """
    GAP = "   "

    def __init__(self, **kwargs):
        super().__init__(markup=False, **kwargs)
        self.items: list[tuple[str, str, str]] = []

    def show(self, items: list[tuple[str, str, str]]) -> None:
        """`items` = [(action, key, label)]; an item without a label is written
        close to the next one (← → error)."""
        self.items = items
        self._draw()

    def on_resize(self) -> None:
        self._draw()

    def _draw(self) -> None:
        width = self.content_size.width
        key_style = Style.parse(f"bold {self.app.current_theme.primary}")
        text, used, group = Text(), 0, Text()
        for action, key, label in self.items:
            item = Text(key, key_style)
            item.append(f" {label}" if label else "", "not bold default")
            item.stylize(Style.from_meta({"command": action}))
            group.append(item)
            if not label:
                group.append(" ")
                continue
            if used and width and used + len(self.GAP) + group.cell_len > width:
                text.append("\n")                       # a command is never split
                used = 0
            elif used:
                text.append(self.GAP)
                used += len(self.GAP)
            text.append(group)
            used += group.cell_len
            group = Text()
        self.update(text)

    def on_click(self, event) -> None:
        action = event.style.meta.get("command") if event.style else None
        if action:
            self.app.run_command(action)
