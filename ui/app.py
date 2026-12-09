"""Textual user interface.

U1: layout and navigation · U2: background analysis · U3: suggestions and commands.
Style review: five selectable looks, dark and light (ui/looks.py, D-47).
U4: per-chunk synchronized scrolling (D-14, D-48).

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

from typing import Callable

from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (Button, Footer, Header, Input, Label, ListItem, ListView,
                             Static)

from core.anchor import Anchor
from core.document import ChunkItem, Document, DocumentError
from llm.analyze import AnalysisError
from llm.schema import AnalysisResult
from ui.looks import ALL_CSS, HIGHLIGHT, resolve_look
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
    ("btn-save", "Save", "s", "save"),
]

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
    """ + ALL_CSS      # every look, each scoped to its own App class (D-47)
    # Letter commands work in lower and upper case (Caps Lock on, D-46).
    BINDINGS = [Binding(f"{key},{key.upper()}", action, label.strip("◀▶ "), key_display=key)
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
        Binding("q,Q", "quit", "Quit", key_display="q"),
    ]

    def __init__(self, document: Document, doc_format: str, file_label: str,
                 model_label: str, analyzer: Analyzer | None = None,
                 look: str | None = None, mode: str | None = None):
        super().__init__()
        self.look, self.mode = resolve_look(look, mode)   # visual style (D-47)
        self.hl = HIGHLIGHT[self.mode]                     # highlight tones for the mode
        self.document = document
        self.doc_format = doc_format
        self.analyzer = analyzer            # None: no analysis (UI only)
        self.base_title = f"{file_label} · {doc_format} · {model_label}"
        self.active = 0                     # active chunk
        self.current: int | None = None     # current suggestion id

    # --- layout ------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(icon=self.look.icon)
        with Horizontal(id="toolbar"):
            for button_id, label, key, _ in TOOLBAR:
                yield Button(self.look.label.format(label=label, key=key),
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
        self.register_theme(self.look.dark)
        self.register_theme(self.look.light)
        self.add_class(self.look.css_class)
        self.theme = self.look.theme(self.mode).name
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
        self.refresh_status()
        if self.analyzer is not None:
            self.analyze_all()

    def on_theme_changed(self, theme) -> None:
        """New theme (e.g. from Ctrl+P): pick the highlight tones for its mode."""
        mode = "dark" if theme.dark else "light"
        if mode == self.mode:
            return
        self.mode, self.hl = mode, HIGHLIGHT[mode]
        for index in range(len(self.document.chunks)):
            self.update_chunk_views(index)
        self.show_details()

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
        chunk = self.document.suggestions[sid].chunk_id
        for index in range(chunk, len(self.document.chunks)):
            self.refresh_chunk(index)
            if index > chunk and self.document.chunks[index].chunk.kind == "text":
                break

    def hints(self) -> str:
        """What the user can do now (D-44): shown under every suggestion."""
        if self.current is None or self.current not in self.document.suggestions:
            return ("n next pending · ↑↓ other chunks · PgUp/PgDn scroll · "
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

    # --- background analysis (U2) ------------------------------------------------
    @work(thread=True, exclusive=True, group="analysis")
    def analyze_all(self) -> None:
        """Analyze every pending text chunk, top-down, one at a time."""
        for index, item in enumerate(self.document.chunks):
            if item.state != "pending":
                continue
            context = self.call_from_thread(self._start_chunk, index)
            try:
                result, anchors = self.analyzer(context, item.chunk.text)
            except AnalysisError as error:
                self.call_from_thread(self._fail_chunk, index, str(error))
                continue
            except ConnectionError as error:          # model server down: stop (C-06 in U6)
                self.call_from_thread(self._fail_chunk, index, str(error))
                self.call_from_thread(self.notify, "Analysis stopped: model server "
                                      "not reachable.", severity="error", timeout=10)
                return
            self.call_from_thread(self._finish_chunk, index, result, anchors, context)

    # These run on the UI thread (called with call_from_thread).
    def _start_chunk(self, index: int) -> str:
        self.document.set_analyzing(index)
        self.refresh_chunk(index)
        return self.document.context_for(index)     # context as it is *now* (D-12)

    def _finish_chunk(self, index: int, result: AnalysisResult,
                      anchors: list[Anchor], context: str) -> None:
        self.document.set_analysis(index, result, anchors, context)
        if index == self.active and self.current is None:
            self.current = self.first_suggestion_of(index)
        self.refresh_chunk(index)

    def _fail_chunk(self, index: int, message: str) -> None:
        self.document.set_error(index, message)
        self.refresh_chunk(index)

    # --- commands (buttons and keys share the same actions, U3) --------------------
    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = {button_id: action for button_id, _, _, action in TOOLBAR}[event.button.id]
        getattr(self, f"action_{action}")()          # same method as the key binding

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

    def action_save(self) -> None:
        self.notify("'save' arrives in step U5.", timeout=2)
