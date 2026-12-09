"""Textual user interface (U1: layout and navigation; U2: background analysis).

Layout (D-09, D-15, D-41):
- header: file, model, counters;
- toolbar: buttons for the main commands, so the app works with the mouse too;
- body: chunk sidebar (clickable) | original text | corrected text,
  one widget per chunk in both panes, the active chunk on a tinted background;
- details pane: the current suggestion (filled from U3);
- footer: key bindings.

The app shows a core.document.Document; it never changes the text itself.
The analysis runs in a background thread, one chunk at a time from the top
(U2): the interface stays usable and is updated after every chunk. The app
does not know the LLM: it receives an `analyzer(context, target)` function
that returns (result, anchors) or raises AnalysisError.
"""

from typing import Callable

from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Footer, Header, Label, ListItem, ListView, Static

from core.anchor import Anchor
from core.document import ChunkItem, Document
from llm.analyze import AnalysisError
from llm.schema import AnalysisResult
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
    ("btn-prev", "◀ Prev", "p", "previous"),
    ("btn-next", "Next ▶", "n", "next"),
    ("btn-save", "Save", "s", "save"),
]


def chunk_label(index: int, item: ChunkItem, document: Document) -> str:
    """Sidebar text of a chunk: number, state symbol, pending count, stale mark."""
    symbol = STATE_SYMBOLS[item.state]
    if item.state == "has_suggestions":
        pending = sum(1 for s in item.suggestion_ids
                      if document.suggestions[s].state == "pending")
        symbol = f"!{pending}"
    stale = " ↻" if item.stale else ""
    return f"{index:>3}  {symbol}{stale}"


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
    """
    BINDINGS = [(key, action, label.strip("◀▶ ")) for _, label, key, action in TOOLBAR] + [
        ("down,j", "chunk(1)", "Next chunk"),
        ("up,k", "chunk(-1)", "Prev chunk"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self, document: Document, doc_format: str, file_label: str,
                 model_label: str, analyzer: Analyzer | None = None):
        super().__init__()
        self.document = document
        self.doc_format = doc_format
        self.analyzer = analyzer            # None: no analysis (UI only)
        self.base_title = f"{file_label} · {doc_format} · {model_label}"
        self.active = 0

    # --- layout ------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="toolbar"):
            for button_id, label, key, _ in TOOLBAR:
                yield Button(f"{label} ({key})", id=button_id, compact=True)
        with Horizontal(id="body"):
            yield ListView(*[ListItem(Label(chunk_label(i, c, self.document)),
                                      id=f"side-{i}", classes=c.state)
                             for i, c in enumerate(self.document.chunks)],
                           id="sidebar")
            with VerticalScroll(id="original", classes="pane"):
                for i, c in enumerate(self.document.chunks):
                    yield Static(render_source(c.chunk.text, self.doc_format),
                                 id=f"orig-{i}", classes=f"chunk {c.chunk.kind}")
            with VerticalScroll(id="corrected", classes="pane"):
                for i, c in enumerate(self.document.chunks):
                    yield Static(render_source(self.document.chunk_text(i), self.doc_format),
                                 id=f"corr-{i}", classes=f"chunk {c.chunk.kind}")
        yield Static("No suggestion selected.", id="details")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#original").border_title = "Original"
        self.query_one("#corrected").border_title = "Corrected"
        self.query_one("#sidebar").border_title = "Chunks"
        self.query_one("#details").border_title = "Suggestion"
        if self.document.chunks:
            self.set_active(0)
        self.query_one("#sidebar").focus()      # arrow keys move between chunks
        self.refresh_status()
        if self.analyzer is not None:
            self.analyze_all()

    # --- active chunk ---------------------------------------------------------
    def set_active(self, index: int) -> None:
        """Highlight chunk `index` in both panes and scroll them to it."""
        if not 0 <= index < len(self.document.chunks):
            return
        for pane in ("orig", "corr"):
            self.query_one(f"#{pane}-{self.active}").remove_class("active")
            widget = self.query_one(f"#{pane}-{index}")
            widget.add_class("active")
            widget.parent.scroll_to_widget(widget, top=True, animate=False)
        self.active = index
        self.show_details()
        sidebar = self.query_one("#sidebar", ListView)
        if sidebar.index != index:
            sidebar.index = index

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
        self.query_one(f"#corr-{index}", Static).update(
            render_source(self.document.chunk_text(index), self.doc_format))
        if index == self.active:
            self.show_details()
        self.refresh_status()

    def show_details(self) -> None:
        """Details pane for the active chunk (full suggestion view in U3)."""
        item = self.document.chunks[self.active]
        lines = {
            "pending": "Not analyzed yet.",
            "analyzing": "Analyzing…",
            "clean": "No errors found in this chunk.",
            "skipped": "Code block: not sent to the model.",
            "error": f"Analysis failed: {item.error}",
        }
        if item.state in lines:
            text = lines[item.state]
        else:
            suggestions = [self.document.suggestions[s] for s in item.suggestion_ids]
            text = "\n".join(f"• {s.suggestion.original!r} → {s.suggestion.replacement!r}"
                             f"  [{s.suggestion.category}]" for s in suggestions)
        self.query_one("#details", Static).update(text)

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
        self.refresh_chunk(index)

    def _fail_chunk(self, index: int, message: str) -> None:
        self.document.set_error(index, message)
        self.refresh_chunk(index)

    # --- commands (buttons and keys share the same actions) -----------------
    def on_button_pressed(self, event: Button.Pressed) -> None:
        action = {button_id: action for button_id, _, _, action in TOOLBAR}[event.button.id]
        getattr(self, f"action_{action}")()          # same method as the key binding

    def _not_yet(self, name: str) -> None:
        self.notify(f"'{name}' arrives in a next step (U3/U5).", timeout=2)

    def action_accept(self) -> None:
        self._not_yet("accept")

    def action_ignore(self) -> None:
        self._not_yet("ignore")

    def action_edit(self) -> None:
        self._not_yet("edit")

    def action_undo(self) -> None:
        self._not_yet("undo")

    def action_previous(self) -> None:
        self._not_yet("previous")

    def action_next(self) -> None:
        self._not_yet("next")

    def action_save(self) -> None:
        self._not_yet("save")
