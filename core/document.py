"""Document model: chunks, suggestions and the user's decisions (see D-37).

The original text is never modified. The corrected text is always
recomputed from the decisions, so any decision can be undone or reverted
at any time. This module knows nothing about the LLM or the UI: it receives
analysis results and user actions, and answers questions about the state.

Main ideas:
- each suggestion is reduced to its *effective edit*: the whole words that
  really change, after removing the beginning and the end that original and
  replacement have in common (idea by Luca, D-37);
- two suggestions conflict only if their effective edits touch the same
  characters; a pending suggestion that conflicts with an applied one is
  blocked, not discarded;
- when the text of a chunk changes, the next text chunk, if already
  analyzed, becomes stale (one step at a time, D-13);
- a re-analysis keeps the decisions of suggestions that come back identical
  (D-38).
"""

from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from core.anchor import Anchor
from core.chunking import Chunk
from core.lines import LineIndex
from core.spaces import fitted, keep_spaces, on_one_line
from core.textfile import FileStyle, write_text_file
from llm.schema import AnalysisResult, Suggestion

ChunkState = Literal["pending", "analyzing", "clean", "has_suggestions",
                     "reviewed", "error", "skipped"]
SuggestionState = Literal["pending", "accepted", "rejected", "edited", "unanchored"]
APPLIED = ("accepted", "edited")

# Characters that end a word besides white space. In LaTeX a word can touch a command:
# in "program.\footnote{This" the word to correct is "This" (D-98).
WORD_BREAKS = {"tex": "{}"}


class DocumentError(Exception):
    """An action that is not allowed (e.g. accepting a blocked suggestion)."""


@dataclass
class Edit:
    """A change to the source: replace source[start:end] with `text`."""

    start: int
    end: int
    text: str

    def touches(self, other: "Edit") -> bool:
        """True if the two edits change the same characters (or insert at the same point)."""
        if self.start == self.end and other.start == other.end:
            return self.start == other.start
        if self.start == self.end:
            return other.start < self.start < other.end
        if other.start == other.end:
            return self.start < other.start < self.end
        return self.start < other.end and other.start < self.end


def _edit_order(edit: Edit) -> tuple[int, int]:
    """Text order of applied edits. An insertion right before a replaced word has the
    same start as the word: it must come first, otherwise the word would replace
    the inserted text instead of the original one."""
    return edit.start, edit.end


def _at_word_boundary(text: str, i: int, breaks: str) -> bool:
    """True if position i is not inside a word: start, end, or next to white space or to
    one of `breaks`."""
    return (i <= 0 or i >= len(text) or text[i - 1].isspace() or text[i].isspace()
            or text[i - 1] in breaks or text[i] in breaks)


def effective_edit(start: int, original: str, replacement: str, breaks: str = "") -> Edit:
    """Reduce 'original -> replacement' (original at `start`) to what really changes.

    The common beginning and end are removed, but only down to whole words:
    'results shows' -> 'results show' becomes 'shows' -> 'show', not 's' -> ''.
    Working on whole words makes conflicts meaningful (two suggestions that
    change the same word always conflict) and gives readable highlights. `breaks`
    are the characters that end a word besides white space (see WORD_BREAKS).
    """
    shortest = min(len(original), len(replacement))
    prefix = 0
    while prefix < shortest and original[prefix] == replacement[prefix]:
        prefix += 1
    while not (_at_word_boundary(original, prefix, breaks)          # back to a word start
               and _at_word_boundary(replacement, prefix, breaks)):
        prefix -= 1
    suffix = 0
    while (suffix < shortest - prefix
           and original[-1 - suffix] == replacement[-1 - suffix]):
        suffix += 1
    while not (_at_word_boundary(original, len(original) - suffix, breaks)
               and _at_word_boundary(replacement, len(replacement) - suffix, breaks)):
        suffix -= 1
    return Edit(start + prefix, start + len(original) - suffix,
                replacement[prefix:len(replacement) - suffix])


@dataclass
class SuggestionItem:
    """A suggestion of one chunk with its anchor and the user's decision."""

    id: int
    chunk_id: int
    suggestion: Suggestion
    anchor: Anchor
    state: SuggestionState = "pending"
    edited_text: str | None = None      # replacement written by the user ("edited")
    pinned: bool = False                # kept through an external edit (see set_analysis)

    @property
    def anchored(self) -> bool:
        return self.anchor.start is not None

    def edit(self, chunk_start: int, breaks: str = "") -> Edit | None:
        """Effective edit in source coordinates (None if not anchored); `breaks` as in
        effective_edit."""
        if not self.anchored:
            return None
        start = chunk_start + self.anchor.start
        replacement = self.edited_text if self.state == "edited" else self.suggestion.replacement
        return effective_edit(start, self.suggestion.original, replacement, breaks)


@dataclass
class ChunkItem:
    chunk: Chunk
    state: ChunkState
    stale: bool = False
    suggestion_ids: list[int] = field(default_factory=list)
    context_used: str | None = None     # context sent at analysis time
    error: str | None = None
    edited: bool = False                # changed in the external editor, to analyze again


@dataclass
class _UndoEntry:
    suggestion_id: int
    state: SuggestionState
    edited_text: str | None


class Document:
    """All chunks of a source text, their suggestions and the decisions taken."""

    def __init__(self, source: str, chunks: list[Chunk], doc_format: str = "md"):
        self.source = source
        self.doc_format = doc_format
        self.word_breaks = WORD_BREAKS.get(doc_format, "")
        self.lines = LineIndex(source)      # hard lines: every reference uses them (D-66)
        self.chunks = [ChunkItem(c, "skipped" if c.kind == "code" else "pending")
                       for c in chunks]
        self.suggestions: dict[int, SuggestionItem] = {}
        self._next_id = 0
        # decisions, and edits made in the external editor (core/external_edit.py)
        self._undo: list = []

    def continue_from(self, previous: "Document", undo: list) -> None:
        """Go on from `previous` after an external edit (or after undoing one): new
        ids do not repeat old ones, and `undo` is what can still be undone."""
        self._next_id = previous._next_id
        self._undo = undo

    # --- analysis results ------------------------------------------------
    def set_analyzing(self, chunk_id: int) -> None:
        self.chunks[chunk_id].state = "analyzing"

    def set_error(self, chunk_id: int, message: str) -> None:
        item = self.chunks[chunk_id]
        item.state, item.error = "error", message

    def set_analysis(self, chunk_id: int, result: AnalysisResult,
                     anchors: list[Anchor], context_used: str) -> list[Suggestion]:
        """Store the analysis of a chunk, replacing any previous one (re-analysis).

        A suggestion that comes back identical (same place, same change: see
        `_key`) is the same suggestion: it keeps its id and its decision, so only
        what really changed needs a new one (D-38). Returns the suggestions
        that were applied (accepted/edited) before and are no longer proposed,
        so that the UI can tell the user that the text of the chunk changed.
        """
        item = self.chunks[chunk_id]
        text_before = self.chunk_text(chunk_id)

        previous: dict[tuple, list[SuggestionItem]] = {}    # key -> same change, applied first
        for sid in item.suggestion_ids:
            old = self.suggestions.pop(sid)
            same = previous.setdefault(self._key(old.suggestion, old.anchor), [])
            same.insert(0 if old.state in APPLIED else len(same), old)

        item.suggestion_ids = []
        for suggestion, anchor in zip(result.suggestions, anchors):
            if anchor.start is not None:        # from here on the quote is the text (D-97)
                suggestion = fitted(suggestion, item.chunk.text[anchor.start:anchor.end])
            same = previous.get(self._key(suggestion, anchor))
            if same:
                new = self._same_again(same.pop(0), suggestion, anchor)
            else:
                new = SuggestionItem(self._next_id, chunk_id, suggestion, anchor,
                                     "pending" if anchor.start is not None else "unanchored")
                self._next_id += 1
            self.suggestions[new.id] = new
            item.suggestion_ids.append(new.id)

        # The author has already seen these corrections in the text of the editor: a
        # new analysis must not take them away (D-77).
        applied = [old for same in previous.values() for old in same if old.state in APPLIED]
        for old in applied:
            if old.pinned:
                self.suggestions[old.id] = old
                item.suggestion_ids.append(old.id)

        # Stale again if the context changed while the model was working (the user
        # decided something in the previous chunk during the call): the result is
        # based on a context that no longer exists (D-13, D-49).
        item.context_used, item.error, item.edited = context_used, None, False
        item.stale = context_used != self.context_for(chunk_id)
        self.refresh_state(chunk_id)
        self._after_text_change(chunk_id, text_before)
        return [old.suggestion for old in applied if not old.pinned]

    def _key(self, suggestion: Suggestion, anchor: Anchor) -> tuple:
        """Identity of a suggestion across analyses of the same chunk: the words it
        really changes (D-37) and how. The model may quote more or fewer words
        around them, especially if those words were changed in the editor."""
        if anchor.start is None:
            return suggestion.original, suggestion.replacement
        edit = effective_edit(anchor.start, suggestion.original, suggestion.replacement,
                              self.word_breaks)
        return edit.start, edit.end, edit.text

    @staticmethod
    def _same_again(old: SuggestionItem, suggestion: Suggestion,
                    anchor: Anchor) -> SuggestionItem:
        """`old`, proposed again: same id and decision, new explanation. If the quote is
        different the old one stays, because `edited_text`, also in the undo stack,
        is the new text of *that* quote."""
        if (suggestion.original, anchor.start) != (old.suggestion.original, old.anchor.start):
            suggestion = suggestion.model_copy(update={
                "original": old.suggestion.original, "replacement": old.suggestion.replacement})
            anchor = old.anchor
        return replace(old, suggestion=suggestion, anchor=anchor)

    # --- user decisions --------------------------------------------------
    def accept(self, sid: int) -> None:
        self._decide(sid, "accepted")

    def reject(self, sid: int) -> None:
        self._decide(sid, "rejected")

    def edit(self, sid: int, replacement: str) -> None:
        """Apply a replacement written by the user instead of the model's one. The user
        writes it on one line: the line breaks of the text are put back (D-97)."""
        original = self.suggestions[sid].suggestion.original
        self._decide(sid, "edited", keep_spaces(original, on_one_line(original), replacement))

    def revert(self, sid: int) -> None:
        """Bring any decided suggestion back to pending."""
        if self.suggestions[sid].state in ("pending", "unanchored"):
            raise DocumentError(f"suggestion {sid} has no decision to revert")
        self._decide(sid, "pending")

    @property
    def next_undo(self):
        """What `u` would undo: a decision, an external edit, or None.

        A decision on a suggestion that a new analysis no longer proposes has
        nothing to undo now, but it may have again once an edit is undone: so
        it is skipped, not forgotten."""
        return next((entry for entry in reversed(self._undo)
                     if not isinstance(entry, _UndoEntry)
                     or entry.suggestion_id in self.suggestions), None)

    def undo(self) -> int | None:
        """Undo the last decision; return the suggestion id, or None if nothing to undo.
        An external edit is undone by core.external_edit.undo_external_edit."""
        entry = self.next_undo
        if entry is None:
            return None
        if not isinstance(entry, _UndoEntry):
            raise DocumentError("the last action is an edit made in the external editor")
        while self._undo.pop() is not entry:                # the skipped ones
            pass
        self._set(entry.suggestion_id, entry.state, entry.edited_text)
        return entry.suggestion_id

    def _decide(self, sid: int, state: SuggestionState, edited_text: str | None = None) -> None:
        item = self.suggestions[sid]
        if item.state == "unanchored":
            raise DocumentError(f"suggestion {sid} is not anchored in the text")
        if state in APPLIED:
            candidate = SuggestionItem(item.id, item.chunk_id, item.suggestion, item.anchor,
                                       state, edited_text)
            blockers = self._conflicts(candidate)
            if blockers:
                raise DocumentError(f"suggestion {sid} conflicts with applied "
                                    f"suggestion(s) {blockers}")
        self._undo.append(_UndoEntry(sid, item.state, item.edited_text))
        self._set(sid, state, edited_text)

    def _set(self, sid: int, state: SuggestionState, edited_text: str | None) -> None:
        item = self.suggestions[sid]
        text_before = self.chunk_text(item.chunk_id)
        item.state, item.edited_text = state, edited_text
        self.refresh_state(item.chunk_id)
        self._after_text_change(item.chunk_id, text_before)

    # --- conflicts -------------------------------------------------------
    def _edit_of(self, item: SuggestionItem) -> Edit | None:
        return item.edit(self.chunks[item.chunk_id].chunk.start, self.word_breaks)

    def _conflicts(self, item: SuggestionItem) -> list[int]:
        """Ids of applied suggestions whose effective edit touches item's one."""
        edit = self._edit_of(item)
        if edit is None:
            return []
        # edits never leave their chunk: only the same chunk can have conflicts
        others = (self.suggestions[i] for i in self.chunks[item.chunk_id].suggestion_ids)
        return [other.id for other in others
                if other.id != item.id and other.state in APPLIED
                and self._edit_of(other).touches(edit)]

    def edit_of(self, sid: int) -> Edit | None:
        """Effective edit of a suggestion in source coordinates (for highlighting)."""
        return self._edit_of(self.suggestions[sid])

    def chunk_lines(self, chunk_id: int) -> tuple[int, int]:
        """First and last hard line of a chunk (numbers of the whole document)."""
        chunk = self.chunks[chunk_id].chunk
        return self.lines.lines_of(chunk.start, chunk.end)

    def suggestion_lines(self, sid: int) -> tuple[int, int] | None:
        """First and last hard line of the words a suggestion really changes."""
        edit = self.edit_of(sid)
        return None if edit is None else self.lines.lines_of(edit.start, edit.end)

    def corrected_span(self, sid: int) -> tuple[int, int] | None:
        """Where a suggestion is in the *current* text of its chunk (start, end).

        Applied: the text it inserted. Not applied: its words, which are still
        there, shifted by the applied edits that come before them.
        """
        item = self.suggestions[sid]
        edit = self._edit_of(item)
        if edit is None:
            return None
        chunk_start = self.chunks[item.chunk_id].chunk.start
        shift = 0
        for other in self.suggestions.values():
            if other.id == sid or other.state not in APPLIED or other.chunk_id != item.chunk_id:
                continue
            e = self._edit_of(other)
            if e.end <= edit.start and not (edit.start == edit.end == e.start and other.id > sid):
                shift += len(e.text) - (e.end - e.start)
        start = edit.start - chunk_start + shift
        length = len(edit.text) if item.state in APPLIED else edit.end - edit.start
        return start, start + length

    @property
    def can_undo(self) -> bool:
        return self.next_undo is not None

    def blocked_by(self, sid: int) -> list[int]:
        """For a pending suggestion: the applied suggestions that block it."""
        item = self.suggestions[sid]
        return self._conflicts(item) if item.state == "pending" else []

    # --- texts -----------------------------------------------------------
    def _applied_edits(self, start: int = 0, end: int | None = None) -> list[Edit]:
        end = len(self.source) if end is None else end
        edits = [self._edit_of(s) for s in self.suggestions.values() if s.state in APPLIED]
        return sorted((e for e in edits if start <= e.start and e.end <= end),
                      key=_edit_order)

    def _apply(self, text: str, offset: int, edits: list[Edit]) -> str:
        for e in reversed(edits):                           # from the end: positions stay valid
            text = text[:e.start - offset] + e.text + text[e.end - offset:]
        return text

    def chunk_text(self, chunk_id: int) -> str:
        """Current text of a chunk: original + applied suggestions of that chunk."""
        c = self.chunks[chunk_id].chunk
        return self._apply(c.text, c.start, self._applied_edits(c.start, c.end))

    def corrected_segments(self, chunk_id: int) -> list[tuple[str, int | None]]:
        """Current text of a chunk as pieces: (text, None) unchanged,
        (text, suggestion id) inserted by an applied suggestion (for highlighting)."""
        c = self.chunks[chunk_id].chunk
        applied = sorted(((self._edit_of(s), s.id) for s in self.suggestions.values()
                          if s.state in APPLIED and s.chunk_id == chunk_id),
                         key=lambda pair: _edit_order(pair[0]))
        segments, pos = [], c.start
        for edit, sid in applied:
            if edit.start > pos:
                segments.append((self.source[pos:edit.start], None))
            if edit.text:
                segments.append((edit.text, sid))
            pos = edit.end
        if pos < c.end:
            segments.append((self.source[pos:c.end], None))
        return segments

    def corrected_text(self) -> str:
        """The whole document with every applied suggestion."""
        return self._apply(self.source, 0, self._applied_edits())

    def context_for(self, chunk_id: int) -> str:
        """Current text of the previous text chunk ('' for the first one) (D-12)."""
        previous = self._neighbour_text_chunk(chunk_id, -1)
        return "" if previous is None else self.chunk_text(previous)

    # --- states ----------------------------------------------------------
    def _neighbour_text_chunk(self, chunk_id: int, step: int) -> int | None:
        i = chunk_id + step
        while 0 <= i < len(self.chunks):
            if self.chunks[i].chunk.kind == "text":
                return i
            i += step
        return None

    def refresh_state(self, chunk_id: int) -> None:
        """State of an analyzed chunk, from the decisions on its suggestions."""
        item = self.chunks[chunk_id]
        anchored = [self.suggestions[s] for s in item.suggestion_ids
                    if self.suggestions[s].anchored]
        if not anchored:
            item.state = "clean"
        elif any(s.state == "pending" for s in anchored):
            item.state = "has_suggestions"
        else:
            item.state = "reviewed"

    def _after_text_change(self, chunk_id: int, text_before: str) -> None:
        """If the chunk text changed, the next analyzed text chunk becomes stale (D-13)."""
        if self.chunk_text(chunk_id) == text_before:
            return
        following = self._neighbour_text_chunk(chunk_id, +1)
        if following is not None and self.chunks[following].state != "pending":
            self.chunks[following].stale = True

    def stale_chunks(self) -> list[int]:
        return [i for i, c in enumerate(self.chunks) if c.stale]

    def summary(self) -> dict:
        """Counts for the status bar and for the warning before saving."""
        counts = {"chunks": len(self.chunks), "stale": len(self.stale_chunks())}
        for c in self.chunks:
            counts[c.state] = counts.get(c.state, 0) + 1
        states = [s.state for s in self.suggestions.values()]
        counts["suggestions_pending"] = states.count("pending")
        counts["suggestions_unanchored"] = states.count("unanchored")
        counts["suggestions_blocked"] = sum(1 for s in self.suggestions
                                            if self.blocked_by(s))
        return counts

    # --- navigation (aspell-style) ----------------------------------------
    def _position(self, sid: int) -> tuple[int, int]:
        """Order of a suggestion in the text: (start of its edit, id) - ties by id."""
        return self._edit_of(self.suggestions[sid]).start, sid

    def _ordered(self, only_pending: bool) -> list[int]:
        items = [s.id for s in self.suggestions.values() if s.anchored
                 and (s.state == "pending" or not only_pending)]
        return sorted(items, key=self._position)

    def _from(self, sid: int | None, position: int | None) -> tuple[int, int] | None:
        """Where a search starts: a suggestion, else a position of the text."""
        if sid is not None and sid in self.suggestions:
            return self._position(sid)
        return None if position is None else (position, -1)     # before those that start there

    def next_suggestion(self, after: int | None = None, only_pending: bool = True,
                        position: int | None = None) -> int | None:
        """The suggestion after `after`; without it, the first one from `position` on
        (from the beginning of the text if that is missing too)."""
        here = self._from(after, position)
        return next((i for i in self._ordered(only_pending)
                     if here is None or self._position(i) > here), None)

    def previous_suggestion(self, before: int | None, only_pending: bool = False,
                            position: int | None = None) -> int | None:
        here = self._from(before, position)
        earlier = [i for i in self._ordered(only_pending)
                   if here is not None and self._position(i) < here]
        return earlier[-1] if earlier else None


def corrected_path(original: Path) -> Path:
    """Where the corrected text is saved: thesis.md -> thesis.corrected.md (D-37)."""
    return original.with_name(f"{original.stem}.corrected{original.suffix}")


def save_corrected(document: Document, original: Path,
                   style: FileStyle = FileStyle()) -> Path:
    """Write the corrected text next to the original, which is never modified.
    `style`: line ending and byte order mark of the original (D-84, D-87)."""
    path = corrected_path(original)
    write_text_file(path, document.corrected_text(), style)
    return path
