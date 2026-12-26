"""Textual user interface: the review screen (redesign, D-67, D-73 ... D-75).

Layout, the same in every look (D-47):
- header: file, model, counters;
- menu bar with drop-down menus (ui/menus.py);
- body: error summary (ui/summary.py) | review pane (ui/review.py): line
  numbers, text with the changes in place, suggestions on the same lines;
- bottom bar: only the commands available now.

Every command is an action of this class; keys, menus and bottom bar are built
from one table (ui/commands.py), so mouse and keyboard do the same things.

The app shows a core.document.Document; every change goes through it.
The analysis runs in a background thread, one chunk at a time from the top
(D-42). The app does not know the LLM: it receives an `analyzer(context,
target)` function that returns (result, anchors) or raises AnalysisError.
"""

from pathlib import Path
from typing import Callable

from textual import work
from textual.app import App, ComposeResult, SuspendNotSupported, SystemCommand
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Header, Static

from core.anchor import Anchor
from core.chunking import chunk_document
from core.document import Document, DocumentError, save_corrected
from core.external_edit import (Chunker, EditResult, ExternalEdit, apply_external_edit,
                                undo_external_edit)
from core.spaces import on_one_line
from core.structure import Structure
from core.textfile import FileStyle
from llm.analyze import AnalysisError, ProviderError
from llm.schema import AnalysisResult
from llm.providers import current_profile, select_provider
from ui.commands import COMMANDS, key_label, key_variants
from ui.dialogs import ChoiceScreen, EditScreen
from ui.editor import AUTO, EditorError, edit_text, resolve_editor
from ui.help import HelpScreen
from ui.looks import ALL_CSS, resolve_look
from ui.menus import CommandBar, MenuBar, MenuScreen, MenuTitle
from ui.review import SEPARATOR, Notice, ReviewView
from ui.settings import SettingsScreen, save_view_settings
from ui.summary import SUMMARY_STYLES, SummaryList, summary_rows

Analyzer = Callable[[str, str], tuple[AnalysisResult, list[Anchor]]]


class ColumnTitles(Static):
    """Titles over the columns of the review pane."""

    DEFAULT_CSS = "ColumnTitles { height: 1; }"

    def fit(self, columns: tuple[int, int, int]) -> None:
        numbers, text, _ = columns
        head = "#".rjust(numbers - 1) + " " if numbers else ""
        self.update(f"{head}{'Text'.ljust(text)}{SEPARATOR}Suggestions")


class EmendatioApp(App):
    """Proofreading interface for one document."""

    TITLE = "Emendatio"
    CSS = """
    #body { height: 1fr; }
    #summary { width: 32; }
    #review { width: 1fr; border: round $primary-darken-2; }
    /* Narrow terminal: the summary leaves more room to the text. "App Screen"
       makes this rule win over the rules of every look. */
    App.-narrow Screen #summary { width: 22; }
    """ + ALL_CSS      # every look, each scoped to its own App class (D-47)
    # Letter commands work in lower and upper case (Caps Lock on, D-46).
    BINDINGS = [Binding(key_variants(command.key), command.action, command.label, show=False)
                for command in COMMANDS.values() if command.key] + [
        # Free reading: scroll without changing the current error (D-48). Priority,
        # so that it works whatever has the focus.
        Binding("pagedown", "scroll_page(1)", "Scroll", show=False, priority=True),
        Binding("pageup", "scroll_page(-1)", "Scroll", show=False, priority=True),
    ]
    NARROW = 100        # columns

    def __init__(self, document: Document, doc_format: str, file_label: str,
                 model_label: str, analyzer: Analyzer | None = None,
                 look: str | None = None, mode: str | None = None,
                 source_path: Path | None = None, config: dict | None = None,
                 line_numbers: bool = True, summary: str = "tree", editor: str = AUTO,
                 chunker: Chunker | None = None, file_style: FileStyle = FileStyle()):
        super().__init__()
        self.look, self.mode = resolve_look(look, mode)   # visual style (D-47)
        self.document = document
        self.doc_format = doc_format
        self.structure = Structure(document.source, doc_format)     # D-72
        self.analyzer = analyzer            # None: no analysis (UI only)
        self.file_label = file_label
        self.base_title = f"{file_label} · {doc_format} · {model_label}"
        self.config = config                # the running configuration (provider, D-55)
        self.line_numbers = line_numbers    # View options (D-75)
        self.summary_style = summary
        self.editor = editor                # external editor: a name, or "auto" (D-76)
        # how the parts changed in the editor are cut again: the same as at the start
        self.chunker = chunker or (
            lambda text: chunk_document(text, 40, 200, doc_format))
        self.cursor = 0                     # where the user is, in the reference text
        self.current: int | None = None     # current suggestion id
        self.source_path = source_path      # None: a text without a file, nothing to save
        self.file_style = file_style        # of the source file, used when saving (D-84)
        self.saved_text = document.source   # text of the last save (D-49)
        self.queue: set[int] = set()        # chunks waiting for the analysis worker
        self.stopped_reason: str | None = None  # why the queue stopped (server down, ...)
        self.stopped_kind = ""                  # its ProviderError kind (what to suggest)
        self.analysis_running = False

    # --- layout ------------------------------------------------------------
    def compose(self) -> ComposeResult:
        yield Header(icon=self.look.icon)
        yield MenuBar(id="menubar")
        with Horizontal(id="body"):
            yield SummaryList(self.summary_style, id="summary")
            with Vertical(id="review"):
                yield ColumnTitles(id="titles", markup=False)
                yield ReviewView(self.document, self.doc_format, self.mode,
                                 self.line_numbers, id="text")
        yield CommandBar(id="commands")

    def on_mount(self) -> None:
        self.apply_look(self.look.name, self.mode)
        # Ctrl+P can switch to any theme: the highlights follow its mode (D-47).
        self.theme_changed_signal.subscribe(self, self.on_theme_changed)
        if self.analyzer is not None:
            self.request_analysis(i for i, c in enumerate(self.document.chunks)
                                  if c.state == "pending")

    def on_resize(self, event) -> None:
        self.set_class(event.size.width < self.NARROW, "-narrow")
        self.call_after_refresh(self.fit_titles)

    def fit_titles(self) -> None:
        self.query_one(ColumnTitles).fit(self.query_one(ReviewView).columns)

    def apply_look(self, name: str, mode: str) -> None:
        """Switch look and mode while the app runs (settings preview, D-52)."""
        look, mode = resolve_look(name, mode)
        self.remove_class(self.look.css_class)
        self.look, self.mode = look, mode
        self.register_theme(look.dark)
        self.register_theme(look.light)
        self.add_class(look.css_class)
        self.theme = look.theme(mode).name
        self.query_one(Header).icon = look.icon
        self.query_one(ReviewView).mode = mode
        self.refresh_all()
        self.call_after_refresh(self.refresh_all)       # with the colours of the new CSS
        self.call_after_refresh(self.fit_titles)

    def on_theme_changed(self, theme) -> None:
        """New theme (e.g. from Ctrl+P): pick the highlight tones for its mode."""
        self.mode = "dark" if theme.dark else "light"
        self.query_one(ReviewView).mode = self.mode
        self.call_after_refresh(self.refresh_all)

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

    def set_view(self, line_numbers: bool | None = None, summary: str | None = None) -> None:
        """Change the View options (menu, keys or Settings), at once."""
        if line_numbers is not None:
            self.line_numbers = line_numbers
            self.query_one(ReviewView).show_numbers = line_numbers
        if summary is not None:
            self.summary_style = summary
        self.refresh_all()
        self.fit_titles()

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        yield SystemCommand("Settings", "Look, view, provider and model (key o)",
                            self.action_settings)

    # --- refresh ---------------------------------------------------------------
    def refresh_all(self) -> None:
        """Show the state of the document: text, suggestions, summary, counters."""
        if self.current is not None and self.current not in self.document.suggestions:
            self.current = None                         # its chunk was analyzed again
        review = self.query_one(ReviewView)
        review.current, review.cursor = self.current, self.cursor
        review.notices = self.notices()
        review.update_view()
        self.refresh_summary()
        self.refresh_status()

    def refresh_summary(self) -> None:
        self.query_one(SummaryList).show(summary_rows(self.document, self.structure),
                                         self.current, self.summary_style)

    def refresh_status(self) -> None:
        """Counters in the header (sub-title) and commands in the bottom bar."""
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
        self.query_one(CommandBar).show(self.available())

    def notices(self) -> list[Notice]:
        """What the user must know about a chunk that is not (well) analyzed: shown
        in the suggestions column, on its first line."""
        found = []
        for item in self.document.chunks:
            start, text, kind = item.chunk.start, None, "info"
            if item.state == "skipped":
                text = "not prose · not analyzed" if self.doc_format == "tex" else \
                    "code block · not analyzed"
            elif item.state == "analyzing":
                text = "… analyzing"
            elif item.state == "error":
                hint = self.restart_hint() if self.stopped_reason else \
                    "Press Ctrl+R to try this part again."
                text, kind = f"✗ Analysis failed: {item.error}. {hint}", "error"
            elif item.state == "pending" and self.stopped_reason and not item.edited:
                text, kind = "○ not analyzed: the analysis stopped (Ctrl+R)", "warning"
            elif item.edited:
                text, kind = "↻ changed in the editor: to analyze again", "warning"
            elif item.stale:
                text, kind = "↻ the text before it changed: Ctrl+R analyzes it again", "warning"
            if text:
                found.append(Notice(start, text, kind))
        return found

    # --- available commands ------------------------------------------------------
    def command_states(self) -> dict[str, tuple[bool, bool | None]]:
        """action -> (it can be used now, checked): for menus and bottom bar (D-44)."""
        s = self.document.suggestions.get(self.current) if self.current is not None else None
        pending = s is not None and s.state == "pending"
        blocked = pending and bool(self.document.blocked_by(s.id))
        return {
            "save": (self.source_path is not None, None),
            "undo": (self.document.can_undo, None),
            "accept": (pending and not blocked, None), "edit": (pending and not blocked, None),
            "ignore": (pending, None), "revert": (s is not None and not pending, None),
            "goto_blocker": (blocked, None),
            "next": (self._neighbour(1, True) is not None, None),
            "previous": (self._neighbour(-1, True) is not None, None),
            "step(1)": (self._neighbour(1, False) is not None, None),
            "step(-1)": (self._neighbour(-1, False) is not None, None),
            "section(1)": (self._section_stop(1) is not None, None),
            "section(-1)": (self._section_stop(-1) is not None, None),
            "chapter(1)": (self._chapter_stop(1) is not None, None),
            "chapter(-1)": (self._chapter_stop(-1) is not None, None),
            "toggle_numbers": (True, self.line_numbers),
            "summary_style('tree')": (True, self.summary_style == "tree"),
            "summary_style('list')": (True, self.summary_style == "list"),
            "reanalyze": (self.analyzer is not None and bool(self.to_reanalyze()), None),
            "mode('chunk')": (True, True), "mode('document')": (False, False),
        }

    def available(self) -> list[tuple[str, str, str]]:
        """Bottom bar: (action, key, label) of the commands that can act now."""
        states = self.command_states()

        def usable(*actions: str) -> list[tuple[str, str, str]]:
            return [(a, key_label(COMMANDS[a].key), COMMANDS[a].short)
                    for a in actions if states.get(a, (True, None))[0]]

        shown = usable("accept", "ignore", "edit", "goto_blocker", "revert")
        for action, label in (("step", "error"), ("section", "section"),
                              ("chapter", "chapter")):
            pair = usable(f"{action}(-1)", f"{action}(1)")
            shown += [(a, key, "") for a, key, _ in pair[:-1]]
            shown += [(a, key, label) for a, key, _ in pair[-1:]]
        return shown + usable("next", "undo", "editor", "reanalyze", "save", "menu",
                              "help", "quit")

    def run_command(self, action: str) -> None:
        """Run a command chosen with the mouse: the same action as its key."""
        self.call_next(self.run_action, action)

    def action_menu(self) -> None:
        self.open_menu(0)

    def open_menu(self, index: int) -> None:
        title = self.query_one(f"#menu-{index}", MenuTitle)
        title.add_class("-open")

        def closed(answer: tuple[str, str | int] | None) -> None:
            title.remove_class("-open")
            if answer is None:
                return
            kind, value = answer
            if kind == "open":
                self.open_menu(value)
            else:
                self.run_command(value)

        self.push_screen(MenuScreen(index, title.region.x, title.region.bottom,
                                    self.command_states()), closed)

    # --- where the user is ---------------------------------------------------------
    def set_current(self, sid: int | None) -> None:
        """Make `sid` the current suggestion and bring it into view."""
        self.current = sid
        if sid is not None:
            self.cursor = self.document.edit_of(sid).start
        self.query_one(ReviewView).select(sid, self.cursor)
        self.refresh_summary()
        self.refresh_status()

    def go_to(self, position: int) -> None:
        """Move the cursor to a place of the text, without a current suggestion."""
        self.current, self.cursor = None, position
        self.query_one(ReviewView).select(None, position)
        self.refresh_summary()
        self.refresh_status()

    def chunk_at(self, position: int) -> int | None:
        """Chunk that contains a position (the next one, between two chunks)."""
        return next((i for i, item in enumerate(self.document.chunks)
                     if position < item.chunk.end), None)

    def first_suggestion_in(self, start: int, end: int) -> int | None:
        """First suggestion to decide in a part of the text, else its first one."""
        inside = [m.sid for m in self.query_one(ReviewView).text.marks
                  if start <= self.document.edit_of(m.sid).start < end]
        pending = [s for s in inside if self.document.suggestions[s].state == "pending"]
        return (pending or inside or [None])[0]

    def _neighbour(self, step: int, only_pending: bool) -> int | None:
        """Next (+1) or previous (-1) suggestion, from the current one or the cursor."""
        if step > 0:
            return self.document.next_suggestion(self.current, only_pending, self.cursor)
        return self.document.previous_suggestion(self.current, only_pending, self.cursor)

    def _section_stop(self, step: int) -> tuple[int, int] | None:
        """(start, end) of the next or previous section; without headings, of the
        next or previous chunk."""
        if self.structure.has_headings:
            parts = [(s.start, s.end) for s in self.structure.sections]
        else:
            parts = [(c.chunk.start, c.chunk.end) for c in self.document.chunks]
        return self._stop(parts, step)

    def _chapter_stop(self, step: int) -> tuple[int, int] | None:
        """(start, end) of the next or previous chapter (None without headings:
        the text is one chapter)."""
        return self._stop([(c.start, c.end) for c in self.structure.chapters], step)

    def _stop(self, parts: list[tuple[int, int]], step: int) -> tuple[int, int] | None:
        """The part `step` places after the one where the cursor is, if there is one."""
        here = max((i for i, (start, _) in enumerate(parts) if start <= self.cursor), default=-1)
        target = here + step
        return parts[target] if 0 <= target < len(parts) else None

    def on_review_view_clicked(self, event: ReviewView.Clicked) -> None:
        if event.sid is not None:
            self.action_select(event.sid)
        else:
            self.go_to(event.position)

    def on_summary_list_picked(self, event: SummaryList.Picked) -> None:
        if event.row.sid is not None:
            self.action_select(event.row.sid)
        else:
            self.go_to(event.row.position)
            self.query_one(ReviewView).scroll_to_position(event.row.position)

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

    def _start_next(self) -> tuple[Document, int, str, str] | None:
        """UI thread: start the first queued chunk. Returns (document, chunk, context,
        target), or None when the queue is empty (and the worker is over)."""
        if not self.queue:
            self.analysis_running = False
            self.refresh_status()
            return None
        index = min(self.queue)
        self.queue.discard(index)
        self.document.set_analyzing(index)
        self.refresh_all()
        return (self.document, index,
                self.document.context_for(index),       # the context as it is *now* (D-12)
                self.document.chunks[index].chunk.text)

    @work(thread=True, exclusive=True, group="analysis")
    def analyze_all(self) -> None:
        """Analyze the queued chunks, top-down, one at a time."""
        while (started := self.call_from_thread(self._start_next)) is not None:
            document, index, context, target = started
            try:
                result, anchors = self.analyzer(context, target)
            except ProviderError as error:            # the model could not answer (D-50)
                if error.stops_queue:                 # server down, model missing, key, quota
                    self.call_from_thread(self._stop_analysis, document, index, str(error),
                                          error.kind)
                    return
                self.call_from_thread(self._fail_chunk, document, index, str(error))  # timeout
                continue
            except AnalysisError as error:            # it answered, nothing usable
                self.call_from_thread(self._fail_chunk, document, index, str(error))
                continue
            except ConnectionError as error:          # an adapter that does not translate
                self.call_from_thread(self._stop_analysis, document, index, str(error))
                return
            except Exception as error:                # a bug: fail this chunk, keep the app
                self.call_from_thread(self._fail_chunk, document, index,
                                      f"unexpected error: {type(error).__name__}: {error}")
                continue
            self.call_from_thread(self._finish_chunk, document, index, result, anchors, context)

    # These run on the UI thread (called with call_from_thread).
    # The text may have changed in the external editor during the call: then the answer
    # is about a document that is no longer there, and is thrown away (D-77).
    def _finish_chunk(self, document: Document, index: int, result: AnalysisResult,
                      anchors: list[Anchor], context: str) -> None:
        if document is not self.document:
            return
        lost = self.document.set_analysis(index, result, anchors, context)
        if index == self.chunk_at(self.cursor) and self.current not in self.document.suggestions:
            self.refresh_all()                        # first result where the user is
            chunk = self.document.chunks[index].chunk
            self.current = self.first_suggestion_in(chunk.start, chunk.end)
        self.refresh_all()
        if lost:                                      # D-38: applied, not proposed again
            changes = "; ".join(on_one_line(f"'{s.original}' → '{s.replacement}'")
                                for s in lost)
            first, last = self.document.chunk_lines(index)
            where = f"Line {first}" if first == last else f"Lines {first}-{last}"
            self.notify(f"{where} analyzed again: {len(lost)} applied correction(s) "
                        f"no longer proposed and removed from the text: {changes}",
                        severity="warning", timeout=12)

    def _fail_chunk(self, document: Document, index: int, message: str) -> None:
        if document is not self.document:
            return
        self.document.set_error(index, message)
        self.refresh_all()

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

    def _stop_analysis(self, document: Document, index: int, message: str,
                       kind: str = "") -> None:
        self.stopped_reason, self.stopped_kind = message, kind   # shown on the chunk
        self._fail_chunk(document, index, message)
        self.queue.clear()                            # Ctrl+R asks again later
        self.analysis_running = False
        self.refresh_all()
        self.notify(f"Analysis stopped: {message}. {self.restart_hint()}",
                    severity="error", timeout=15)

    # --- commands --------------------------------------------------------------------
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
        self.refresh_all()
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

        self.push_screen(EditScreen(on_one_line(s.suggestion.original),
                                    on_one_line(s.suggestion.replacement)), done)

    def action_undo(self) -> None:
        """u: the last thing done, a decision or an edit in the external editor (D-79)."""
        if isinstance(self.document.next_undo, ExternalEdit):
            again = self.show_document(undo_external_edit(self.document))
            self.notify("Edit made in the external editor undone." + again, timeout=5)
            return
        sid = self.document.undo()
        if sid is None:
            self.notify("Nothing to undo.", timeout=2)
            return
        self.refresh_all()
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
        self.refresh_all()
        self.set_current(sid)

    def action_select(self, sid: int) -> None:
        """A click on the words, on the suggestion or on the summary row (D-44)."""
        if sid in self.document.suggestions:
            self.set_current(sid)

    def _go(self, sid: int | None, nothing: str) -> None:
        if sid is None:
            self.notify(nothing, timeout=2)
        else:
            self.set_current(sid)

    def action_next(self) -> None:
        """n: next suggestion *to decide* (aspell jump)."""
        self._go(self._neighbour(1, True), "No more pending suggestions.")

    def action_previous(self) -> None:
        """p: previous suggestion to decide."""
        self._go(self._neighbour(-1, True), "No pending suggestion before this one.")

    def action_step(self, direction: int) -> None:
        """←/→: previous/next suggestion of any state, word by word (D-44)."""
        self._go(self._neighbour(direction, False), "No other suggestion in this direction.")

    def action_section(self, direction: int) -> None:
        """↑/↓: previous/next section, on its first error to decide (D-67)."""
        self._go_to_part(self._section_stop(direction), "section")

    def action_chapter(self, direction: int) -> None:
        """Ctrl+↑/↓: previous/next chapter, on its first error to decide (D-83)."""
        self._go_to_part(self._chapter_stop(direction), "chapter")

    def _go_to_part(self, stop: tuple[int, int] | None, name: str) -> None:
        if stop is None:
            self.notify(f"No other {name} in this direction.", timeout=2)
            return
        self.go_to(stop[0])
        review = self.query_one(ReviewView)
        review.scroll_to_position(stop[0])
        sid = self.first_suggestion_in(*stop)
        if sid is not None:
            self.set_current(sid)               # scrolls more only if it is not visible

    def action_editor(self) -> None:
        """x: the current text in the external editor, at the current line (D-68)."""
        name = resolve_editor(self.editor)
        line = self.query_one(ReviewView).cursor_line
        text = problem = None
        try:
            with self.suspend():                # the app waits; the terminal is the editor's
                # An error must not leave this block: Textual would not take the
                # terminal back, and the app would stay without a screen.
                try:
                    text = edit_text(self.document.corrected_text(), line, name,
                                     self.editor_file())
                except (EditorError, OSError) as error:
                    problem = error
        except SuspendNotSupported:
            self.notify("This terminal cannot be left to another program.",
                        severity="error", timeout=6)
            return
        if problem is not None:
            self.notify(f"External editor: {problem}.", severity="error", timeout=12)
        else:
            self.text_edited(text, name)

    def editor_file(self) -> str:
        """Name of the temporary file: the one of the document, with its extension."""
        return self.source_path.name if self.source_path else f"text.{self.doc_format}"

    def text_edited(self, text: str, name: str = "the editor") -> None:
        """Take the text that comes out of the editor as the new text (D-77)."""
        result = apply_external_edit(self.document, text, self.chunker)
        if result is None:
            self.notify(f"No changes from {name}.", timeout=3)
            return
        again = self.show_document(result)
        message = f"Text updated from {name}."
        if result.removed:
            message += f" {len(result.removed)} suggestion(s) on the changed words removed."
        self.notify(message + again, timeout=5)

    def show_document(self, result: EditResult) -> str:
        """Put a new document in place of the current one and analyze what changed;
        returns what to tell the user about the analysis."""
        interrupted = self.analysis_running         # also what was still to do goes on
        self.document = result.document
        self.structure = Structure(self.document.source, self.doc_format)
        self.query_one(ReviewView).document = self.document
        self.queue.clear()                          # the numbers of the chunks changed
        if self.current not in self.document.suggestions:
            self.current, self.cursor = None, result.first_change
        self.refresh_all()
        if self.current is not None:
            self.set_current(self.current)
        else:
            self.go_to(self.cursor)
        self.fit_titles()                           # line numbers may have one digit more
        if self.analyzer is None:
            return ""
        waiting = [i for i, c in enumerate(self.document.chunks)
                   if interrupted and c.state == "pending"]
        self.request_analysis([*result.changed, *waiting])
        return f" Analyzing {len(result.changed)} changed part(s) again." if result.changed else ""

    def action_goto_blocker(self) -> None:
        blockers = self.document.blocked_by(self.current) if self.current is not None else []
        self._go(blockers[0] if blockers else None, "This suggestion is not blocked.")

    def action_scroll_page(self, direction: int) -> None:
        """PgDn / PgUp: scroll by one page; the current error stays."""
        review = self.query_one(ReviewView)
        if direction > 0:
            review.scroll_page_down(animate=False)
        else:
            review.scroll_page_up(animate=False)

    def action_toggle_numbers(self) -> None:
        """g: line numbers on or off (kept for the next start, like every setting)."""
        self.set_view(line_numbers=not self.line_numbers)
        self._keep_view_settings()

    def action_summary_style(self, name: str) -> None:
        self.set_view(summary=name)
        self._keep_view_settings()

    def action_toggle_summary_style(self) -> None:
        """t: the other presentation of the error summary."""
        other = SUMMARY_STYLES[(SUMMARY_STYLES.index(self.summary_style) + 1)
                               % len(SUMMARY_STYLES)]
        self.action_summary_style(other)

    def _keep_view_settings(self) -> None:
        problem = save_view_settings(self.line_numbers, self.summary_style)
        if problem:
            self.notify(problem, severity="warning", timeout=6)

    def action_mode(self, name: str) -> None:
        """Analysis mode (D-65): only the chunk mode for now, document mode is phase 6."""
        if name != "chunk":
            self.notify("Document mode is not available yet.", timeout=3)

    def action_settings(self) -> None:
        """o: settings dialog, also in the Ctrl+P palette."""
        self.push_screen(SettingsScreen())

    def action_help(self) -> None:
        """?: keys and colours."""
        self.push_screen(HelpScreen(self.mode))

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
            self.notify("This text has no file to save to.", timeout=3)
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
            path = save_corrected(self.document, self.source_path, self.file_style)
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
