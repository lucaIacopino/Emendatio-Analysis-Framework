"""Textual user interface.

U1: layout and navigation · U2: background analysis · U3: suggestions and commands.
Style review: five selectable looks, dark and light (ui/looks.py, D-47).
U4: per-chunk synchronized scrolling (D-14, D-48).
U5: re-analysis queue (Ctrl+R), save, warnings before saving and quitting (C-08, D-49).

Layout (D-09, D-15, D-41):
- header: file, model, counters;
- toolbar: a button for every command, each with its key (mouse + keyboard);
- body: chunk sidebar (clickable) | original text | corrected text,
  one widget per chunk in both panes, the active chunk on a tinted background;
- details pane: the current suggestion;
- footer: key bindings.

The app shows a core.document.Document; every change goes through it.
The analysis runs in a background thread, one chunk at a time from the top
(U2). The app does not know the LLM: it receives an `analyzer(context,
target)` function that returns (result, anchors) or raises AnalysisError.
"""

from pathlib import Path
from typing import Callable

from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (Button, Footer, Header, Input, Label, ListItem, ListView,
                             Static)

from core.anchor import Anchor
from core.document import ChunkItem, Document, DocumentError, save_corrected
from llm.analyze import AnalysisError, ProviderError
from llm.schema import AnalysisResult
from llm.providers import current_profile, select_provider
from ui.looks import ALL_CSS, HIGHLIGHT, resolve_look
from ui.settings import SettingsScreen
from ui.render import render_source

Analyzer = Callable[[str, str], tuple[AnalysisResult, list[Anchor]]]

STATE_SYMBOLS = {
    "pending": "○", "analyzing": "…", "clean": "✓", "reviewed": "✓",
    "has_suggestions": "!", "error": "✗", "skipped": "·",
}

TOOLBAR = [   # (button id, label, key, action) - every button has a key (D-41)
    ("btn-accept", "Accept", "a", "accept"),
    ("btn-ignore", "Ignore", "i", "ignore"),
    ("btn-edit", "Edit", "e", "edit"),
    ("btn-undo", "Undo", "u", "undo"),
    ("btn-revert", "Revert", "r", "revert"),
    ("btn-prev", "◀ Prev", "p", "previous"),    # previous / next *pending* (aspell jump)
    ("btn-next", "Next ▶", "n", "next"),
    ("btn-reanalyze", "Re-analyze", "ctrl+r", "reanalyze"),   # stale, failed, not analyzed
    ("btn-save", "Save", "s", "save"),
]


def key_label(key: str) -> str:
    """How a key is shown on buttons and in the footer: ctrl+r -> ^r."""
    return key.replace("ctrl+", "^")


def key_variants(key: str) -> str:
    """Letters in lower and upper case (Caps Lock, D-46); other keys as they are."""
    return f"{key},{key.upper()}" if len(key) == 1 else key

# Highlight colours (D-45): red = original words that change, green = new words,
# yellow = not decided yet, blue = kept as written (ignored); strong = the
# suggestion being reviewed, soft = already decided. The tones depend on the
# mode (dark / light) and live in ui/looks.py with the visual styles (D-47).


def chunk_label(index: int, item: ChunkItem, document: Document) -> str:
    """Sidebar text of a chunk: number, state symbol, pending count, stale mark."""
    symbol = STATE_SYMBOLS[item.state]
    if item.state == "has_suggestions":
        pending = sum(1 for s in item.suggestion_ids
                      if document.suggestions[s].state == "pending")
        symbol = f"!{pending}"
    stale = " ↻" if item.stale else ""
    return f"{index:>3}  {symbol}{stale}"


class Toolbar(Horizontal):
    """The row of command buttons; goes on two rows when it does not fit (C-10)."""

    def on_resize(self, event) -> None:
        self.app.fit_toolbar()       # its own size is already the new one here


class ChunkView(Static):
    """One chunk in a pane; a click on a highlighted word selects its suggestion."""

    _last_width = 0

    def on_resize(self, event) -> None:
        """New width (terminal resized, scrollbar shown): the text wraps differently,
        so the chunk must be aligned again (D-14). Height changes are ignored:
        they are caused by the alignment itself."""
        if event.size.width != self._last_width:
            self._last_width = event.size.width
            self.app.align_chunk(int(self.id.split("-")[1]))

    def on_click(self, event) -> None:
        sid = event.style.meta.get("suggestion") if event.style else None
        if sid is not None:
            self.app.action_select(sid)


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
        event.stop()                                 # not a toolbar button of the app
        self.dismiss(event.button.id.removeprefix("choice-"))

    def action_choose(self, key: str) -> None:
        self.dismiss(key)


class EmendatioApp(App):
    """Proofreading interface for one document."""

    TITLE = "Emendatio"
    CSS = """
    #toolbar { height: auto; padding: 0 1; }
    #toolbar Button { min-width: 10; margin-right: 1; }
    #body { height: 1fr; }
    #sidebar { width: 14; border: round $primary-darken-2; }
    .pane { width: 1fr; border: round $primary-darken-2; padding: 0 1; }
    .chunk { margin-bottom: 1; }
    .chunk.code { color: $text-muted; }
    .chunk.active { background: $boost; }
    #details { height: 7; border: round $primary-darken-2; padding: 0 1; }
    /* chunk states in the sidebar (basic colours; style review after U3) */
    #sidebar .analyzing { color: $warning; }
    #sidebar .has_suggestions { color: $accent; text-style: bold; }
    #sidebar .clean, #sidebar .reviewed { color: $success; }
    #sidebar .error { color: $error; }
    #sidebar .skipped { color: $text-muted; }
    /* Narrow terminal (C-10, D-51): buttons on two rows, decisions above,
       navigation and file below. "App Screen" makes these rules win over
       the rules of every look (more specific selectors). */
    App Screen #toolbar.-two-rows { layout: grid; grid-size: 5; grid-columns: auto;
                                    height: auto; }
    App Screen #toolbar.-two-rows #btn-prev,
    App Screen #toolbar.-two-rows #btn-reanalyze { margin-left: 0; }
    """ + ALL_CSS      # every look, each scoped to its own App class (D-47)
    # Letter commands work in lower and upper case (Caps Lock on, D-46).
    BINDINGS = [Binding(key_variants(key), action, label.strip("◀▶ "),
                        key_display=key_label(key))
                for _, label, key, action in TOOLBAR] + [
        Binding("down,j,J", "chunk(1)", "Next chunk", key_display="↓ j"),
        Binding("up,k,K", "chunk(-1)", "Prev chunk", key_display="↑ k"),
        Binding("right,l,L", "step(1)", "Next word", show=False),
        Binding("left,h,H", "step(-1)", "Prev word", show=False),
        Binding("b,B", "goto_blocker", "Blocker", show=False),
        # Free reading: scroll both panes without changing the active chunk (D-48).
        # Priority, otherwise the focused sidebar would scroll itself.
        Binding("pagedown", "scroll_page(1)", "Scroll", show=False, priority=True),
        Binding("pageup", "scroll_page(-1)", "Scroll", show=False, priority=True),
        Binding("o,O", "settings", "Settings", key_display="o"),
        Binding("q,Q", "quit", "Quit", key_display="q"),
    ]

    def __init__(self, document: Document, doc_format: str, file_label: str,
                 model_label: str, analyzer: Analyzer | None = None,
                 look: str | None = None, mode: str | None = None,
                 source_path: Path | None = None, config: dict | None = None):
        super().__init__()
        self.look, self.mode = resolve_look(look, mode)   # visual style (D-47)
        self.hl = HIGHLIGHT[self.mode]                     # highlight tones for the mode
        self.document = document
        self.doc_format = doc_format
        self.analyzer = analyzer            # None: no analysis (UI only)
        self.file_label = file_label
        self.base_title = f"{file_label} · {doc_format} · {model_label}"
        self.config = config                # the running configuration (provider, D-55)
        self.active = 0                     # active chunk
        self.current: int | None = None     # current suggestion id
        self.source_path = source_path      # None: built-in sample, nothing to save
        self.saved_text = document.source   # text of the last save (D-49)
        self.queue: set[int] = set()        # chunks waiting for the analysis worker
        self.toolbar_width: int | None = None   # width of the toolbar on one row (C-10)
        self.stopped_reason: str | None = None  # why the queue stopped (server down, ...)
        self.stopped_kind = ""                  # its ProviderError kind (what to suggest)
        self.analysis_running = False

    # --- layout ------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(icon=self.look.icon)
        with Toolbar(id="toolbar"):
            for button_id, label, key, _ in TOOLBAR:
                yield Button(self.look.label.format(label=label, key=key_label(key)),
                             id=button_id, compact=True)
        with Horizontal(id="body"):
            yield ListView(*[ListItem(Label(chunk_label(i, c, self.document)),
                                      id=f"side-{i}", classes=c.state)
                             for i, c in enumerate(self.document.chunks)],
                           id="sidebar")
            with VerticalScroll(id="original", classes="pane"):
                for i, c in enumerate(self.document.chunks):
                    yield ChunkView(self.original_text(i), id=f"orig-{i}",
                                    classes=f"chunk {c.chunk.kind}")
            with VerticalScroll(id="corrected", classes="pane"):
                for i, c in enumerate(self.document.chunks):
                    yield ChunkView(self.corrected_text(i), id=f"corr-{i}",
                                    classes=f"chunk {c.chunk.kind}")
        yield Static("No suggestion selected.", id="details")
        yield Footer()

    def on_mount(self) -> None:
        self.apply_look(self.look.name, self.mode, redraw=False)
        # Ctrl+P can switch to any theme: the highlights follow its mode (D-47).
        self.theme_changed_signal.subscribe(self, self.on_theme_changed)
        self.query_one("#original").border_title = "Original"
        self.query_one("#corrected").border_title = "Corrected"
        self.query_one("#sidebar").border_title = "Chunks"
        self.query_one("#details").border_title = "Suggestion"
        # Synchronized scrolling (D-14): the panes follow each other (D-48).
        original, corrected = self.query_one("#original"), self.query_one("#corrected")
        self.watch(original, "scroll_y", lambda y: self._follow(corrected, y), init=False)
        self.watch(corrected, "scroll_y", lambda y: self._follow(original, y), init=False)
        if self.document.chunks:
            self.set_active(0)
        self.query_one("#sidebar").focus()      # arrow keys move between chunks
        self.call_after_refresh(self.fit_toolbar)
        self.refresh_status()
        if self.analyzer is not None:
            self.request_analysis(i for i, c in enumerate(self.document.chunks)
                                  if c.state == "pending")

    def apply_look(self, name: str, mode: str, redraw: bool = True) -> None:
        """Switch look and mode while the app runs (settings preview, D-52)."""
        look, mode = resolve_look(name, mode)
        self.remove_class(self.look.css_class)
        self.look = look
        self.register_theme(look.dark)
        self.register_theme(look.light)
        self.add_class(look.css_class)
        self.theme = look.theme(mode).name
        self.mode, self.hl = mode, HIGHLIGHT[mode]
        self.query_one(Header).icon = look.icon
        for button_id, label, key, _ in TOOLBAR:
            self.query_one(f"#{button_id}", Button).label = look.label.format(
                label=label, key=key_label(key))
        # Button widths changed: measure again once the new CSS is laid out.
        # One refresh applies the new styles, the next lays the buttons out:
        # measuring after only one would read the widths of the old look.
        self.toolbar_width = None
        self.call_after_refresh(self.call_after_refresh, self.fit_toolbar)
        if redraw:
            for index in range(len(self.document.chunks)):
                self.update_chunk_views(index)
            self.show_details()

    def set_provider(self, provider: str, model: str) -> None:
        """Switch provider and model while the app runs (Settings, D-55).

        The analyzer reads the same configuration object, so the next chunks
        are analyzed with the new model; the run log records it per record.
        Raises ProviderConfigError if the choice cannot work.
        """
        select_provider(self.config, provider, model)
        name, profile = current_profile(self.config)
        language = self.config["document"]["language"]
        self.base_title = f"{self.file_label} · {self.doc_format} · " \
                          f"{name}: {profile['model']} · {language}"
        self.refresh_status()

    def action_settings(self) -> None:
        """o: settings dialog (look and mode), also in the Ctrl+P palette."""
        self.push_screen(SettingsScreen())

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        yield SystemCommand("Settings", "Look and mode of Emendatio (key o)",
                            self.action_settings)

    def on_theme_changed(self, theme) -> None:
        """New theme (e.g. from Ctrl+P): pick the highlight tones for its mode."""
        mode = "dark" if theme.dark else "light"
        if mode == self.mode:
            return
        self.mode, self.hl = mode, HIGHLIGHT[mode]
        for index in range(len(self.document.chunks)):
            self.update_chunk_views(index)
        self.show_details()

    # --- toolbar on one or two rows (C-10, D-51) ------------------------------------
    def fit_toolbar(self) -> None:
        """One row if the buttons fit, otherwise two rows (decisions / navigation).

        The one-row width depends on the look. It is measured every time the
        toolbar is on one row (so a measure taken too early is corrected by the
        next call) and remembered for when it is on two rows. After a change of
        look (toolbar_width = None) on two rows, it goes back to one row to measure.
        """
        toolbar = self.query_one("#toolbar")
        if not toolbar.has_class("-two-rows"):
            buttons = list(toolbar.query(Button))
            if not buttons or buttons[-1].region.width == 0:
                return                                   # not laid out yet
            self.toolbar_width = buttons[-1].region.right - buttons[0].region.x
        elif self.toolbar_width is None:                 # new look while on two rows
            toolbar.remove_class("-two-rows")
            self.call_after_refresh(self.call_after_refresh, self.fit_toolbar)
            return
        toolbar.set_class(self.toolbar_width > toolbar.content_region.width, "-two-rows")

    # --- synchronized scrolling (U4, D-14, D-48) --------------------------------
    def update_chunk_views(self, index: int) -> None:
        """Redraw chunk `index` in both panes, then align its height."""
        self.query_one(f"#orig-{index}", Static).update(self.original_text(index))
        self.query_one(f"#corr-{index}", Static).update(self.corrected_text(index))
        self.align_chunk(index)

    def align_chunk(self, index: int) -> None:
        """Give chunk `index` the height of its longer version in both panes (D-14).

        The natural height of each version is the number of lines of its text
        wrapped at the current width (computed by Textual, as for layout).
        With equal heights for every chunk, the two panes have the same total
        height, so the same scroll position shows the same chunks.
        """
        views = [self.query_one(f"#{pane}-{index}", ChunkView) for pane in ("orig", "corr")]
        heights = []
        for view in views:
            width = view.content_size.width
            if width <= 0:                 # not laid out yet: on_resize will call again
                return
            text_height = view.get_content_height(view.size, view.size, width)
            heights.append(text_height + view.styles.gutter.height)
        height = max(heights)
        for view in views:
            view.styles.height = height

    @staticmethod
    def _follow(pane, y: float) -> None:
        """Scroll `pane` to `y` (no loop: when it already is there, nothing happens)."""
        if pane.scroll_y != y:
            pane.scroll_to(y=y, animate=False)

    def action_scroll_page(self, direction: int) -> None:
        """PgDn / PgUp: scroll both panes by one page; the active chunk stays."""
        pane = self.query_one("#original", VerticalScroll)
        if direction > 0:
            pane.scroll_page_down(animate=False)
        else:
            pane.scroll_page_up(animate=False)

    # --- texts with highlights (U3) --------------------------------------------
    @staticmethod
    def _clickable(style: str, sid: int) -> Style:
        """Highlight style carrying the suggestion id, read by ChunkView on click (D-44).

        A custom meta key is used instead of Textual's '@click' links, because
        link styling would override the highlight colours.
        """
        return Style.parse(style) + Style.from_meta({"suggestion": sid})

    def original_text(self, index: int) -> Text:
        """Original chunk with every anchored suggestion marked by its state."""
        item = self.document.chunks[index]
        text = render_source(item.chunk.text, self.doc_format)
        for sid in item.suggestion_ids:
            edit = self.document.edit_of(sid)
            if edit is None:
                continue
            state = self.document.suggestions[sid].state
            style = {"pending": self.hl["pending"], "rejected": self.hl["kept"]}.get(
                state, self.hl["accepted"])
            if sid == self.current:
                style = self.hl["current_left"]
            start, end = edit.start - item.chunk.start, edit.end - item.chunk.start
            if start == end:                       # pure insertion: mark the next char
                end = min(start + 1, len(item.chunk.text))
            text.stylize(self._clickable(style, sid), start, end)
        return text

    def corrected_text(self, index: int) -> Text:
        """Current chunk text: inserted text highlighted, current suggestion marked."""
        text = Text()
        for piece, sid in self.document.corrected_segments(index):
            if sid is None:
                text.append(piece)
            else:
                text.append(piece, style=self._clickable(self.hl["applied"], sid))
        for sid in self.document.chunks[index].suggestion_ids:   # every word clickable
            span = self.document.corrected_span(sid)
            if span is not None and span[0] < span[1]:
                state = self.document.suggestions[sid].state
                style = {"pending": self.hl["pending"],          # yellow: still to decide
                         "rejected": self.hl["kept"]}.get(state, "")  # blue: kept as written
                text.stylize(self._clickable(style, sid), *span)
        if self.current is not None and self.current in self.document.suggestions \
                and self.document.suggestions[self.current].chunk_id == index:
            span = self.document.corrected_span(self.current)
            if span is not None:
                start, end = span
                if start == end:                   # deletion: mark the next char
                    end = min(start + 1, len(text.plain))
                text.stylize(self._clickable(self.hl["current_right"], self.current), start, end)
        return text

    # --- active chunk and current suggestion --------------------------------------
    def set_active(self, index: int, pick_suggestion: bool = True) -> None:
        """Highlight chunk `index` in both panes and scroll them to it."""
        if not 0 <= index < len(self.document.chunks):
            return
        previous = self.active
        for pane in ("orig", "corr"):
            self.query_one(f"#{pane}-{previous}").remove_class("active")
            widget = self.query_one(f"#{pane}-{index}")
            widget.add_class("active")
            widget.parent.scroll_to_widget(widget, top=True, animate=False)
        self.active = index
        if pick_suggestion:
            self.set_current(self.first_suggestion_of(index))
        sidebar = self.query_one("#sidebar", ListView)
        if sidebar.index != index:
            sidebar.index = index
        self.show_details()

    def first_suggestion_of(self, index: int) -> int | None:
        """First pending suggestion of a chunk, else its first anchored one."""
        ids = [s for s in self.document.chunks[index].suggestion_ids
               if self.document.suggestions[s].anchored]
        ids.sort(key=lambda s: (self.document.edit_of(s).start, s))   # text order
        pending = [s for s in ids if self.document.suggestions[s].state == "pending"]
        return (pending or ids or [None])[0]

    def set_current(self, sid: int | None) -> None:
        """Make `sid` the current suggestion (and its chunk the active one)."""
        old, self.current = self.current, sid
        chunks = {self.document.suggestions[s].chunk_id
                  for s in (old, sid) if s is not None and s in self.document.suggestions}
        if sid is not None:
            chunk = self.document.suggestions[sid].chunk_id
            if chunk != self.active:
                self.set_active(chunk, pick_suggestion=False)
        for chunk in chunks:
            self.update_chunk_views(chunk)
        self.show_details()

    def action_chunk(self, step: int) -> None:
        self.set_active(self.active + step)

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if event.list_view.index is not None and event.list_view.index != self.active:
            self.set_active(event.list_view.index)

    # --- status and refresh ---------------------------------------------------
    def refresh_status(self) -> None:
        """Counters in the header (sub-title)."""
        text_chunks = [c for c in self.document.chunks if c.chunk.kind == "text"]
        done = sum(1 for c in text_chunks if c.state not in ("pending", "analyzing"))
        summary = self.document.summary()
        parts = [self.base_title, f"analyzed {done}/{len(text_chunks)}",
                 f"{summary['suggestions_pending']} pending"]
        if summary["stale"]:
            parts.append(f"{summary['stale']} stale")
        if summary.get("error"):
            parts.append(f"{summary['error']} failed")
        self.sub_title = " · ".join(parts)
        self.update_controls()

    def refresh_chunk(self, index: int) -> None:
        """Redraw everything that depends on chunk `index`."""
        item = self.document.chunks[index]
        side = self.query_one(f"#side-{index}", ListItem)
        side.set_classes(item.state)
        side.query_one(Label).update(chunk_label(index, item, self.document))
        self.update_chunk_views(index)
        if index == self.active:
            self.show_details()
        self.refresh_status()

    def refresh_after_decision(self, sid: int) -> None:
        """A decision changes its chunk and possibly the stale mark of the next one."""
        self.refresh_from(self.document.suggestions[sid].chunk_id)

    def hints(self) -> str:
        """What the user can do now (D-44): shown under every suggestion."""
        if self.current is None or self.current not in self.document.suggestions:
            retry = "^r re-analyze · " if self.document.chunks[self.active].state == "error" \
                or self.stopped_reason else ""
            return (f"{retry}n next pending · ↑↓ other chunks · PgUp/PgDn scroll · "
                    "click an underlined word")
        s = self.document.suggestions[self.current]
        if s.state == "pending" and self.document.blocked_by(s.id):
            return ("b go to the blocking suggestion (then r to revert it) · "
                    "i ignore this one · ←→ other words")
        if s.state == "pending":
            return "a accept · i ignore · e edit · ←→ other words · n next pending"
        return "r revert (back to pending) · u undo last action · ←→ other words"

    def update_controls(self) -> None:
        """Grey out the buttons that cannot act on the current suggestion (D-44)."""
        s = self.document.suggestions.get(self.current) if self.current is not None else None
        pending = s is not None and s.state == "pending"
        blocked = pending and bool(self.document.blocked_by(s.id))
        enabled = {
            "btn-accept": pending and not blocked, "btn-edit": pending and not blocked,
            "btn-ignore": pending, "btn-revert": s is not None and not pending,
            "btn-undo": self.document.can_undo,
            "btn-reanalyze": self.analyzer is not None and bool(self.to_reanalyze()),
        }
        for button_id, on in enabled.items():
            self.query_one(f"#{button_id}", Button).disabled = not on

    def show_details(self) -> None:
        """Details pane: the current suggestion, or the state of the active chunk."""
        self.update_controls()
        details = self.query_one("#details", Static)
        item = self.document.chunks[self.active]
        if self.current is None or self.current not in self.document.suggestions:
            lines = {
                "pending": "Not analyzed yet.",
                "analyzing": "Analyzing…",
                "clean": "No errors found in this chunk.",
                "skipped": "Code block: not sent to the model.",
                "error": f"Analysis failed: {item.error}",
            }
            text = Text(lines.get(item.state, "All suggestions of this chunk are decided."))
            if self.stopped_reason and item.state in ("pending", "error"):
                if item.state == "pending":
                    text.append(f"\nThe analysis stopped: {self.stopped_reason}.")
                text.append("\n" + self.restart_hint(), style="bold")
            elif item.state == "error":
                text.append("\nPress Ctrl+R or click Re-analyze to try this chunk again.",
                            style="bold")
            text.append("\nWhat you can do: " + self.hints(), style="italic")
            details.update(text)
            return
        s = self.document.suggestions[self.current]
        anchored = sorted((x for x in item.suggestion_ids
                           if self.document.suggestions[x].anchored),
                          key=lambda x: (self.document.edit_of(x).start, x))
        hidden = len(item.suggestion_ids) - len(anchored)
        header = (f"Suggestion {anchored.index(s.id) + 1}/{len(anchored)} · "
                  f"{s.suggestion.category} · {s.suggestion.severity} · {s.state}")
        if hidden:
            header += f"  (+{hidden} not found in the text)"
        text = Text(header + "\n", style="bold")
        text.append(s.suggestion.original, style=self.hl["accepted"])
        text.append("  →  ")
        replacement = s.edited_text if s.state == "edited" else s.suggestion.replacement
        text.append(replacement, style=self.hl["applied"])
        text.append("\n" + s.suggestion.explanation)
        blockers = self.document.blocked_by(s.id)
        if blockers:
            names = ", ".join(repr(self.document.suggestions[b].suggestion.original)
                              for b in blockers)
            text.append(f"\nBlocked: it changes the same words as the accepted "
                        f"suggestion {names}.", style="bold red")
        text.append("\nWhat you can do: " + self.hints(), style="italic")
        details.update(text)

    # --- background analysis (U2) and re-analysis queue (U5) ------------------------
    def to_reanalyze(self) -> list[int]:
        """Text chunks that Ctrl+R would analyze: stale, failed or not analyzed yet."""
        return [i for i, c in enumerate(self.document.chunks)
                if c.chunk.kind == "text" and c.state != "analyzing"
                and (c.stale or c.state in ("pending", "error"))
                and i not in self.queue]

    def request_analysis(self, indexes) -> None:
        """Add chunks to the queue; start the worker if it is not running (D-49).

        The queue lives on the UI thread; the worker takes one chunk at a time
        (always the first in the text) through call_from_thread, so a request
        made while it runs is simply picked up by the same worker.
        """
        self.queue.update(indexes)
        if self.queue and not self.analysis_running:
            self.stopped_reason = None                # a new attempt: the reason is old news
            self.analysis_running = True
            self.analyze_all()
        self.refresh_status()

    def _next_in_queue(self) -> int | None:
        """UI thread: first queued chunk, or None (and the worker is over)."""
        if not self.queue:
            self.analysis_running = False
            self.refresh_status()
            return None
        index = min(self.queue)
        self.queue.discard(index)
        return index

    @work(thread=True, exclusive=True, group="analysis")
    def analyze_all(self) -> None:
        """Analyze the queued chunks, top-down, one at a time."""
        while (index := self.call_from_thread(self._next_in_queue)) is not None:
            context = self.call_from_thread(self._start_chunk, index)
            try:
                result, anchors = self.analyzer(context, self.document.chunks[index].chunk.text)
            except ProviderError as error:            # the model could not answer (D-50)
                if error.stops_queue:                 # server down, model missing, key, quota
                    self.call_from_thread(self._stop_analysis, index, str(error), error.kind)
                    return
                self.call_from_thread(self._fail_chunk, index, str(error))   # e.g. timeout
                continue
            except AnalysisError as error:            # it answered, nothing usable
                self.call_from_thread(self._fail_chunk, index, str(error))
                continue
            except ConnectionError as error:          # an adapter that does not translate
                self.call_from_thread(self._stop_analysis, index, str(error))
                return
            except Exception as error:                # a bug: fail this chunk, keep the app
                self.call_from_thread(self._fail_chunk, index,
                                      f"unexpected error: {type(error).__name__}: {error}")
                continue
            self.call_from_thread(self._finish_chunk, index, result, anchors, context)

    # These run on the UI thread (called with call_from_thread).
    def _start_chunk(self, index: int) -> str:
        self.document.set_analyzing(index)
        self.refresh_chunk(index)
        return self.document.context_for(index)     # context as it is *now* (D-12)

    def _finish_chunk(self, index: int, result: AnalysisResult,
                      anchors: list[Anchor], context: str) -> None:
        lost = self.document.set_analysis(index, result, anchors, context)
        if self.current is not None and self.current not in self.document.suggestions:
            self.current = None                       # its chunk was re-analyzed
        if index == self.active and self.current is None:
            self.current = self.first_suggestion_of(index)
        self.refresh_from(index)
        if lost:                                      # D-38: applied, not proposed again
            changes = "; ".join(f"'{s.original}' → '{s.replacement}'" for s in lost)
            self.notify(f"Chunk {index} re-analyzed: {len(lost)} applied correction(s) "
                        f"no longer proposed and removed from the text: {changes}",
                        severity="warning", timeout=12)

    def _fail_chunk(self, index: int, message: str) -> None:
        self.document.set_error(index, message)
        self.refresh_chunk(index)

    def restart_hint(self) -> str:
        """What to do after a stop, depending on why it stopped (D-50, D-54, D-56)."""
        if self.stopped_kind == "auth":
            return "Add or fix the API key in Settings (o), then press Ctrl+R or click Re-analyze."
        if self.stopped_kind == "rate_limited":
            return ("Free-tier limit reached: wait a minute (or change provider in "
                    "Settings, o), then press Ctrl+R or click Re-analyze.")
        if self.stopped_kind == "model_missing":
            return ("Choose an available model in Settings (o) or install it, "
                    "then press Ctrl+R or click Re-analyze.")
        return "When it is solved (e.g. Ollama started again), press Ctrl+R or click Re-analyze."

    def _stop_analysis(self, index: int, message: str, kind: str = "") -> None:
        self.stopped_reason, self.stopped_kind = message, kind   # shown in the details pane
        self._fail_chunk(index, message)
        self.queue.clear()                            # Ctrl+R asks again later
        self.analysis_running = False
        self.refresh_status()
        self.show_details()
        self.notify(f"Analysis stopped: {message}. {self.restart_hint()}",
                    severity="error", timeout=15)

    def refresh_from(self, index: int) -> None:
        """Redraw a chunk and the next text chunk (its stale mark may have changed)."""
        for i in range(index, len(self.document.chunks)):
            self.refresh_chunk(i)
            if i > index and self.document.chunks[i].chunk.kind == "text":
                break

    # --- commands (buttons and keys share the same actions, U3) --------------------
    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = {button_id: action for button_id, _, _, action in TOOLBAR}.get(event.button.id)
        if action is not None:
            getattr(self, f"action_{action}")()      # same method as the key binding


    def _current_or_warn(self) -> int | None:
        if self.current is None:
            self.notify("No suggestion selected.", timeout=2)
        return self.current

    def _decide(self, method, *args) -> None:
        """Apply a decision on the current suggestion, then go to the next pending one."""
        sid = self._current_or_warn()
        if sid is None:
            return
        if self.document.suggestions[sid].state != "pending":
            self.notify("Already decided: use Revert (r) to change it.", timeout=3)
            return
        try:
            method(sid, *args)
        except DocumentError as error:
            self.notify(str(error), severity="error", timeout=4)
            return
        self.refresh_after_decision(sid)
        following = self.document.next_suggestion(sid)
        self.set_current(following if following is not None else sid)
        if following is None:
            self.notify("No more pending suggestions after this one.", timeout=2)

    def action_accept(self) -> None:
        self._decide(self.document.accept)

    def action_ignore(self) -> None:
        self._decide(self.document.reject)

    def action_edit(self) -> None:
        sid = self._current_or_warn()
        if sid is None:
            return
        s = self.document.suggestions[sid]
        if s.state != "pending":
            self.notify("Already decided: use Revert (r) to change it.", timeout=3)
            return

        def done(replacement: str | None) -> None:
            if replacement is not None:
                self._decide(self.document.edit, replacement)

        self.push_screen(EditScreen(s.suggestion.original, s.suggestion.replacement), done)

    def action_undo(self) -> None:
        sid = self.document.undo()
        if sid is None:
            self.notify("Nothing to undo.", timeout=2)
            return
        self.refresh_after_decision(sid)
        self.set_current(sid)

    def action_revert(self) -> None:
        sid = self._current_or_warn()
        if sid is None:
            return
        try:
            self.document.revert(sid)
        except DocumentError as error:
            self.notify(str(error), timeout=3)
            return
        self.refresh_after_decision(sid)
        self.set_current(sid)

    def action_select(self, sid: int) -> None:
        """Click on a highlighted word (either pane) selects its suggestion (D-44)."""
        if sid in self.document.suggestions:
            self.set_current(sid)

    def action_next(self) -> None:
        """Next *pending* suggestion, crossing chunks (aspell jump)."""
        following = self.document.next_suggestion(self.current)
        if following is None:
            self.notify("No more pending suggestions.", timeout=2)
        else:
            self.set_current(following)

    def action_previous(self) -> None:
        """Previous *pending* suggestion."""
        if self.current is None:
            self.notify("No suggestion selected.", timeout=2)
            return
        earlier = self.document.previous_suggestion(self.current, only_pending=True)
        if earlier is None:
            self.notify("No pending suggestion before this one.", timeout=2)
        else:
            self.set_current(earlier)

    def action_step(self, direction: int) -> None:
        """←/→: previous/next suggestion of any state, word by word (D-44)."""
        if self.current is None:
            target = self.document.next_suggestion(None, only_pending=False)
        elif direction > 0:
            target = self.document.next_suggestion(self.current, only_pending=False)
        else:
            target = self.document.previous_suggestion(self.current, only_pending=False)
        if target is None:
            self.notify("No other suggestion in this direction.", timeout=2)
        else:
            self.set_current(target)

    def action_goto_blocker(self) -> None:
        blockers = self.document.blocked_by(self.current) if self.current is not None else []
        if not blockers:
            self.notify("This suggestion is not blocked.", timeout=2)
        else:
            self.set_current(blockers[0])

    # --- re-analysis, save and quit (U5, C-08, D-49) -----------------------------
    def action_reanalyze(self) -> None:
        """Ctrl+R: analyze again every stale or failed chunk, and the ones never analyzed."""
        if self.analyzer is None:
            self.notify("Started with --no-analyze: no model to call.", timeout=3)
            return
        chunks = self.to_reanalyze()
        if not chunks:
            self.notify("Nothing to re-analyze.", timeout=2)
            return
        self.request_analysis(chunks)
        self.notify(f"Re-analyzing {len(chunks)} chunk(s).", timeout=2)

    @property
    def has_unsaved_changes(self) -> bool:
        """True if the corrected text differs from the last saved one (or from the
        original, before the first save): undoing everything means no changes."""
        return self.document.corrected_text() != self.saved_text

    def open_problems(self) -> list[str]:
        """What is not finished yet, for the warnings before saving or quitting."""
        summary = self.document.summary()
        waiting = sum(1 for c in self.document.chunks if c.chunk.kind == "text"
                      and c.state in ("pending", "analyzing", "error"))
        problems = []
        if summary["stale"]:
            problems.append(f"{summary['stale']} chunk(s) changed context and should be "
                            "re-analyzed (↻).")
        if waiting:
            problems.append(f"{waiting} chunk(s) not analyzed yet or failed.")
        if summary["suggestions_pending"]:
            problems.append(f"{summary['suggestions_pending']} suggestion(s) still to decide: "
                            "they are saved as in the original.")
        return problems

    def action_save(self) -> None:
        """s: write <name>.corrected.<ext>; warn first if something is unfinished."""
        if self.source_path is None:
            self.notify("Built-in sample text: there is no file to save to.", timeout=3)
            return
        problems = self.open_problems()
        if not problems:
            self.save_now()
            return
        can_reanalyze = self.analyzer is not None and bool(self.to_reanalyze())
        choices = ([("r", "Re-analyze")] if can_reanalyze else []) + \
            [("s", "Save anyway"), ("c", "Cancel")]

        def done(choice: str) -> None:
            if choice == "s":
                self.save_now()
            elif choice == "r":
                self.action_reanalyze()

        self.push_screen(ChoiceScreen("Save the corrected text?", "\n".join(problems),
                                      choices), done)

    def save_now(self) -> bool:
        try:
            path = save_corrected(self.document, self.source_path)
        except OSError as error:
            self.notify(f"Could not save: {error}", severity="error", timeout=8)
            return False
        self.saved_text = self.document.corrected_text()
        self.notify(f"Saved: {path.name} (the original is unchanged).", timeout=4)
        return True

    def action_quit(self) -> None:
        """q: quit; if there are unsaved corrections, ask first (never lose work)."""
        if self.source_path is None or not self.has_unsaved_changes:
            self.exit()
            return
        message = "\n".join(["The corrections are not saved."] + self.open_problems())

        def done(choice: str) -> None:
            if choice == "s":
                if self.save_now():
                    self.exit()
            elif choice == "q":
                self.exit()

        self.push_screen(ChoiceScreen("Quit Emendatio?", message,
                                      [("s", "Save and quit"), ("q", "Quit without saving"),
                                       ("c", "Cancel")]), done)
