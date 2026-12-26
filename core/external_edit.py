"""A new version of the text, written in an external editor (D-68, D-76, D-77, D-79).

The editor receives the *current* text (accepted corrections included) and may
change anything. `apply_external_edit` compares the two versions, line by line
and then word by word inside the lines that changed (difflib), and builds a new
Document:

- what comes out of the editor is exactly the new current text;
- a suggestion whose words were not touched stays, open or decided, and moves
  with them; a decision can still be undone or reverted. Its words are those it
  really changes (D-37), not the longer quote of the model;
- a suggestion whose words were changed is removed: the author has just
  rewritten them. If it was applied, they stay as the author left them;
- the chunks with changes are cut again (only there) and must be analyzed
  again; the others keep their analysis.

To keep the decisions revertible, the reference text of the new document has
the original words where a kept correction is applied: as before, reference
text + applied corrections = current text.

The edit goes on the undo stack as a difference: the changed lines before and
after, and the suggestions of the chunks that were cut again. No copy of the
text is kept; `undo_external_edit` applies the difference backwards.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from itertools import accumulate
from typing import Callable

from core.chunking import Chunk
from core.current import CurrentText
from core.document import (APPLIED, ChunkItem, Document, DocumentError, SuggestionItem,
                           effective_edit)
from core.lines import LineIndex

Chunker = Callable[[str], list[Chunk]]


@dataclass
class EditResult:
    """The new document and what happened to the old one."""

    document: Document
    changed: list[int]          # chunks to analyze: they have changes
    removed: list[int]          # ids of the suggestions removed with their words
    first_change: int           # where the first difference is, in the new reference text


@dataclass(frozen=True)
class _Piece:
    """A piece of the new reference text; `old` = where it was in the old one."""

    text: str
    old: int | None


# --- what the author did not change ----------------------------------------------
# A word may contain hyphens and apostrophes; every other symbol is on its own, so
# that a comma added after a word is not a change of the word.
_WORD = re.compile(r"[^\W_]+(?:[-'\u2019][^\W_]+)*|[^\w\s]|_")

Run = tuple[int, int, int]      # start in the old, start in the new, how many


def unchanged_runs(old: list[str], new: list[str]) -> list[Run]:
    """Runs of equal items (lines, or words) of two lists, in order."""
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    old_middle, new_middle = old[head:len(old) - tail], new[head:len(new) - tail]
    # On very long passages the frequent words cannot start a run, only continue one
    # (difflib "autojunk"): otherwise the time grows with the square of the length.
    middle = SequenceMatcher(None, old_middle, new_middle,
                             autojunk=len(old_middle) * len(new_middle) > 1_000_000)
    runs = [(0, 0, head)] if head else []
    runs += [(a + head, b + head, n) for a, b, n in middle.get_matching_blocks() if n]
    return runs + ([(len(old) - tail, len(new) - tail, tail)] if tail else [])


def _without_coincidences(runs: list[Run], old: list[int], new: list[int]) -> list[Run]:
    """Leave out what is equal only by chance in a passage that was written again.

    Two different sentences always share some "of" or "the", and two different
    parts of a text an empty line: they were not left there by the author. A run
    is a coincidence if the changes on both sides are more than twice as long; text
    only added (or only deleted) next to it, like a new paragraph, does not count.
    `old` and `new` = the length of each item (1 for a word, its words for a line).
    """
    old_sum, new_sum = [0, *accumulate(old)], [0, *accumulate(new)]
    def gap(i: int, j: int, a: int, b: int, words: int) -> int:
        """How long is the change between old[i:a] and new[j:b]."""
        before, after = old_sum[a] - old_sum[i], new_sum[b] - new_sum[j]
        return max(before, after) if before and after or not words else 0

    while True:
        ends = [(0, 0)] + [(a + n, b + n) for a, b, n in runs] + [(len(old), len(new))]
        kept = []
        for k, (a, b, n) in enumerate(runs):
            words = old_sum[a + n] - old_sum[a]             # 0: an empty line
            following = runs[k + 1][:2] if k + 1 < len(runs) else ends[-1]
            if min(gap(*ends[k], a, b, words), gap(*ends[k + 1], *following, words)) <= 2 * words:
                kept.append((a, b, n))
        if len(kept) == len(runs):
            return runs
        runs = kept


def _unchanged_words(old: str, new: str) -> list[tuple[int, int, int]]:
    """Unchanged words of a changed passage: (start, end, start in the new passage).

    Words next to each other are one span only if what separates them did not
    change either; the spaces around a span belong to it if they are the same.
    """
    a, b = list(_WORD.finditer(old)), list(_WORD.finditer(new))
    runs = unchanged_runs([m.group() for m in a], [m.group() for m in b])
    spans = [(0, 0, 0)]                                     # the borders of the passage
    for i, j, n in _without_coincidences(runs, [1] * len(a), [1] * len(b)):
        spans += [(a[i + k].start(), a[i + k].end(), b[j + k].start()) for k in range(n)]
    spans.append((len(old), len(old), len(new)))

    result = [spans[0]]
    for start, end, new_start in spans[1:]:
        last_start, last_end, last_new = result[-1]
        new_end = last_new + last_end - last_start
        while last_end < start and new_end < new_start and old[last_end].isspace() \
                and old[last_end] == new[new_end]:          # spaces after the last span
            last_end, new_end = last_end + 1, new_end + 1
        while last_end < start and new_end < new_start and old[start - 1].isspace() \
                and old[start - 1] == new[new_start - 1]:   # spaces before this one
            start, new_start = start - 1, new_start - 1
        result[-1] = (last_start, last_end, last_new)
        result.append((start, end, new_start))
    return result


class _Unchanged:
    """What did not change, as spans of characters: (start, end, start in the new text)."""

    def __init__(self, old: str, new: str):
        a, b = LineIndex(old), LineIndex(new)
        old_lines = [a.text_of(k + 1) for k in range(a.count)]
        new_lines = [b.text_of(k + 1) for k in range(b.count)]
        runs = _without_coincidences(unchanged_runs(old_lines, new_lines),
                                     [len(_WORD.findall(line)) for line in old_lines],
                                     [len(_WORD.findall(line)) for line in new_lines])
        lines = [(a.start_of(i + 1), a.end_of(i + n), b.start_of(j + 1)) for i, j, n in runs]
        self.spans: list[tuple[int, int, int]] = []
        end = new_end = 0
        for span in lines + [(len(old), len(old), len(new))]:
            for s, e, n in _unchanged_words(old[end:span[0]], new[new_end:span[2]]):
                self._add(end + s, end + e, new_end + n)
            self._add(*span)
            end, new_end = span[1], span[2] + span[1] - span[0]
        self._starts = [span[0] for span in self.spans]

    def _add(self, start: int, end: int, new_start: int) -> None:
        if self.spans:
            s, e, n = self.spans[-1]
            if e == start and n + e - s == new_start:       # goes on without interruption
                self.spans[-1] = (s, end, n)
                return
            if start == end:
                return
        self.spans.append((start, end, new_start))

    def find(self, start: int, end: int) -> int | None:
        """The span that contains old[start:end]; a position may also be next to it."""
        i = bisect_right(self._starts, start) - 1
        return i if i >= 0 and end <= self.spans[i][1] else None


# --- the words of a suggestion ----------------------------------------------------
def _word_before(text: str, i: int) -> int:
    """Start of the last word of text[:i] (i if there is none)."""
    before = text[:i].rstrip()
    return len(before) - len(before.split()[-1]) if before else i


def _word_after(text: str, i: int) -> int:
    """End of the first word of text[i:] (i if there is none)."""
    after = text[i:].lstrip()
    return len(text) - len(after) + len(after.split()[0]) if after else i


def own_words(document: Document, s: SuggestionItem) -> tuple[int, int]:
    """The words of the reference text that a suggestion not applied is about.

    Those it changes; for words to add, which are not in the text, the words on
    both sides of their place; for a repeated word to delete, both copies.
    """
    chunk, edit = document.chunks[s.chunk_id].chunk, document.edit_of(s.id)
    text, start, end = chunk.text, edit.start - chunk.start, edit.end - chunk.start
    if start == end:
        start, end = _word_before(text, start), _word_after(text, end)
        while end > edit.end - chunk.start and not text[end - 1].isalnum():
            end -= 1                                        # not the comma after the word
    elif not edit.text.strip():
        deleted = text[start:end].split()
        before, after = _word_before(text, start), _word_after(text, end)
        if len(deleted) == 1 and text[before:start].split() == deleted:
            start = before
        if len(deleted) == 1 and text[end:after].split() == deleted:
            end = after
    return chunk.start + start, chunk.start + end


def _quotes(document: Document, s: SuggestionItem) -> list[tuple[int, int]]:
    """Which part of its quote a suggestion can keep, from the best: all of it, or
    only the words it changes, if the others were changed in the editor."""
    chunk_start = document.chunks[s.chunk_id].chunk.start
    start, end = chunk_start + s.anchor.start, chunk_start + s.anchor.end
    texts = [s.suggestion.replacement] + ([s.edited_text] if s.state == "edited" else [])
    edits = [effective_edit(start, s.suggestion.original, text, document.word_breaks)
             for text in texts]
    first, last = min(e.start for e in edits), max(e.end for e in edits)
    if first < last:
        return [(start, end), (first, last)]
    quote = document.source[start:end]                      # words to add: next to a word
    before = start + _word_before(quote, first - start)
    after = start + _word_after(quote, first - start)
    return [(start, end), (before, after), (before, first), (first, after)]


def _narrowed(s: SuggestionItem, left: int, right: int) -> SuggestionItem:
    """`s` with a shorter quote: `left` and `right` characters less."""
    def cut(text: str) -> str:
        return text[left:len(text) - right]

    suggestion = s.suggestion.model_copy(update={
        "original": cut(s.suggestion.original), "replacement": cut(s.suggestion.replacement)})
    return replace(s, suggestion=suggestion,
                   edited_text=None if s.edited_text is None else cut(s.edited_text))


# --- the new reference text ----------------------------------------------------------
def _pieces(document: Document, current: CurrentText, unchanged: _Unchanged, new: str,
            kept: set[int]) -> tuple[list[_Piece], dict[int, int]]:
    """The new reference text: the new text, with the original words back where a
    kept correction is applied; and where each of these corrections is in it."""
    inside: dict[int, list[tuple[int, int, int]]] = {}      # span -> its kept corrections
    plain = []                                              # the others: words of the author
    for m in current.marks:
        if m.state in APPLIED and m.sid in kept:
            inside.setdefault(unchanged.find(m.start, m.end), []).append((m.start, m.end, m.sid))
        elif m.state in APPLIED:
            plain.append((m.start, m.end))
    pieces, done, corrections = [], 0, {}                   # done: position in `new`
    for i, (start, end, new_start) in enumerate(unchanged.spans):
        pieces.append(_Piece(new[done:new_start], None))    # written by the author
        position = start
        for a, b, sid in inside.get(i, []):
            pieces += _copied(current, position, a, plain)
            corrections[sid] = sum(len(p.text) for p in pieces)
            edit = document.edit_of(sid)
            pieces.append(_Piece(document.source[edit.start:edit.end], edit.start))
            position = b
        pieces += _copied(current, position, end, plain)
        done = new_start + end - start
    pieces.append(_Piece(new[done:], None))
    return [p for p in pieces if p.text], corrections


def _copied(current: CurrentText, start: int, end: int,
            plain: list[tuple[int, int]]) -> list[_Piece]:
    """current.text[start:end] with its old positions; the words of a correction
    that is not kept become plain text of the author."""
    pieces = []
    for a, b in plain:
        if b <= start or a >= end:
            continue
        a, b = max(a, start), min(b, end)
        if start < a:
            pieces.append(_Piece(current.text[start:a], current.to_reference(start)))
        pieces.append(_Piece(current.text[a:b], None))
        start = b
    if start < end:
        pieces.append(_Piece(current.text[start:end], current.to_reference(start)))
    return pieces


class _Moves:
    """Old positions of the reference text -> new ones."""

    def __init__(self, pieces: list[_Piece]):
        self.runs: list[list[int]] = []                     # old start, old end, new start
        position = 0
        for piece in pieces:
            size = len(piece.text)
            if piece.old is not None:
                last = self.runs[-1] if self.runs else None
                if last and last[1] == piece.old and last[2] + last[1] - last[0] == position:
                    last[1] += size                         # goes on without interruption
                else:
                    self.runs.append([piece.old, piece.old + size, position])
            position += size
        self._starts = [run[0] for run in self.runs]

    def span(self, start: int, end: int) -> tuple[int, int] | None:
        """Where old[start:end] is now, if it is still there and in one piece."""
        i = bisect_right(self._starts, start) - 1
        if i < 0 or end > self.runs[i][1]:
            return None
        shift = self.runs[i][2] - self.runs[i][0]
        return start + shift, end + shift


def _joined(text: str, chunk_start: int, chunk_end: int) -> tuple[bool, bool]:
    """Does the paragraph of a chunk go on before it, and after it?"""
    before = text[:chunk_start]
    after = text[chunk_end:]
    gap_before = before[len(before.rstrip()):]
    gap_after = after[:len(after) - len(after.lstrip())]
    return (bool(before.strip()) and gap_before.count("\n") < 2,
            bool(after.strip()) and gap_after.count("\n") < 2)


def _between_spaces(text: str, start: int, end: int) -> bool:
    """text[start:end] does not begin or end inside a word."""
    return (start == 0 or text[start - 1].isspace()) and \
        (end == len(text) or text[end].isspace())


def _new_chunks(document: Document, source: str, moves: _Moves, words_kept: set[int],
                chunker: Chunker) -> list[tuple[Chunk, ChunkItem | None]]:
    """Chunks of the new reference text, each with its old item if it did not change."""
    kept = []
    for item in document.chunks:
        chunk = item.chunk
        if any(document.suggestions[sid].anchored and sid not in words_kept
               for sid in item.suggestion_ids):
            continue        # e.g. the author changed words that a correction had added
        span = moves.span(chunk.start, chunk.end)
        # text written right before or after makes its paragraph a different one
        if span is not None and (chunk.kind == "code" or (
                _between_spaces(source, *span) and _joined(source, *span) ==
                _joined(document.source, chunk.start, chunk.end))):
            kept.append((*span, item))
    result, position = [], 0
    for start, end, item in kept + [(len(source), len(source), None)]:
        for chunk in chunker(source[position:start]):       # only what is between them
            result.append((chunk.kind, position + chunk.start, position + chunk.end, None))
        if item is not None:
            result.append((item.chunk.kind, start, end, item))
        position = end
    whole = chunker(source)                                 # what is code: the format knows
    if [(s, e) for kind, s, e, _ in result if kind == "code"] != \
            [(c.start, c.end) for c in whole if c.kind == "code"]:
        # a code block opened or closed in the editor changes what follows: cut again
        old = {(s, e, item.chunk.kind): item for s, e, item in kept}
        result = [(c.kind, c.start, c.end, old.get((c.start, c.end, c.kind)))
                  for c in whole]
    return [(Chunk(i, kind, s, e, source[s:e]), item)
            for i, (kind, s, e, item) in enumerate(result)]


def apply_external_edit(document: Document, new_text: str,
                        chunker: Chunker) -> EditResult | None:
    """The document after the external editor; None if the text did not change."""
    current = CurrentText(document)
    if new_text.endswith("\n") and not current.text.endswith("\n"):
        new_text = new_text[:-1]            # editors add a final newline when they save
    if new_text == current.text:
        return None

    unchanged = _Unchanged(current.text, new_text)
    anchored = [s for s in document.suggestions.values() if s.anchored]
    marks, kept = {m.sid: m for m in current.marks}, set()
    for s in anchored:
        words = (marks[s.id].start, marks[s.id].end) if s.state in APPLIED \
            else current.span(*own_words(document, s))
        if unchanged.find(*words) is not None:
            kept.add(s.id)

    while True:
        pieces, corrections = _pieces(document, current, unchanged, new_text, kept)
        source, moves = "".join(p.text for p in pieces), _Moves(pieces)
        chunks = _new_chunks(document, source, moves, kept, chunker)
        places = _places(document, kept, moves, chunks, corrections)
        lost = {sid for sid in kept - places.keys()
                if document.suggestions[sid].state in APPLIED}
        if not lost:
            break
        kept -= lost        # an applied one that has no place any more: only its words stay

    result = _build(document, source, chunks, places)
    result.continue_from(document, [*document._undo, _difference(document, result, chunks)])
    first = next(i for i, (a, b) in enumerate(zip(current.text + "\0", new_text + "\0"))
                 if a != b)
    position = CurrentText(result).to_reference(min(first, len(new_text)))
    return EditResult(
        result,
        changed=[c.id for c, item in chunks if item is None and c.kind == "text"],
        removed=[s.id for s in anchored if s.id not in result.suggestions],
        first_change=min(position, len(source)))


def _places(document: Document, kept: set[int], moves: _Moves,
            chunks: list[tuple[Chunk, ChunkItem | None]],
            corrections: dict[int, int]) -> dict[int, SuggestionItem]:
    """The suggestions that still have a place, in their new chunk. An applied one must
    be exactly where its words are in the text of the author (`corrections`)."""
    starts, places = [c.start for c, _ in chunks], {}
    for sid in sorted(kept):
        s = document.suggestions[sid]
        old, edit = document.chunks[s.chunk_id].chunk.start, document.edit_of(sid)
        for start, end in _quotes(document, s):
            span = moves.span(start, end) if start < end else None
            i = bisect_right(starts, span[0]) - 1 if span else -1
            if i < 0 or span[1] > chunks[i][0].end or chunks[i][0].kind != "text":
                continue
            chunk_start = chunks[i][0].start
            new = replace(
                _narrowed(s, start - old - s.anchor.start, old + s.anchor.end - end),
                chunk_id=i, anchor=replace(s.anchor, start=span[0] - chunk_start,
                                           end=span[1] - chunk_start))
            # it must be the same change at the same place
            change = new.edit(chunk_start, document.word_breaks)
            if (change.start - span[0], change.end - span[0], change.text) == \
                    (edit.start - start, edit.end - start, edit.text) \
                    and corrections.get(sid, change.start) == change.start:
                places[sid] = new
                break
    return places


def _build(document: Document, source: str, chunks: list[tuple[Chunk, ChunkItem | None]],
           places: dict[int, SuggestionItem]) -> Document:
    """The new Document, with the state that is still valid."""
    new = Document(source, [chunk for chunk, _ in chunks], document.doc_format)
    ids: dict[int, list[int]] = {}
    for item in document.chunks:                            # same order as before
        for sid in item.suggestion_ids:
            if sid in places:
                ids.setdefault(places[sid].chunk_id, []).append(sid)
    for (chunk, old), item in zip(chunks, new.chunks):
        item.suggestion_ids = ids.get(chunk.id, [])
        for sid in item.suggestion_ids:
            new.suggestions[sid] = replace(places[sid], pinned=places[sid].pinned or old is None)
        if old is None:                                     # changed: to analyze again
            if item.suggestion_ids:
                new.refresh_state(chunk.id)
                item.stale = True
            item.edited = chunk.kind == "text"
            continue
        if old.state != "analyzing":                        # that result will be discarded
            item.state = old.state
        item.stale, item.edited, item.error = old.stale, old.edited, old.error
        item.context_used = old.context_used
        for sid in old.suggestion_ids:                      # not found in the text: for the
            s = document.suggestions[sid]                   # statistics, with their chunk
            if not s.anchored:
                item.suggestion_ids.append(sid)
                new.suggestions[sid] = replace(s, chunk_id=chunk.id)
    for item in new.chunks:                                 # the text before it changed (D-13)
        if item.context_used is not None and item.context_used != new.context_for(item.chunk.id):
            item.stale = True
    return new


# --- undoing an external edit (D-79) ---------------------------------------------------
@dataclass(frozen=True)
class _Hunk:
    """Lines of the reference text changed by an edit (without their newlines)."""

    line: int                   # where they are in the new text, 0-based
    before: list[str]
    after: list[str]


@dataclass(frozen=True)
class _Analysis:
    """What was known about a chunk that was cut again, its decisions included."""

    item: ChunkItem             # without its text
    suggestions: list[SuggestionItem]


@dataclass(frozen=True)
class ExternalEdit:
    """An edit on the undo stack: only what is needed to go back."""

    hunks: list[_Hunk]
    # the old chunks: kind, start, end, and the chunk that is the same in the new
    # document or, if it was cut again, its analysis
    chunks: list[tuple[str, int, int, int | _Analysis]]


def _difference(old: Document, new: Document,
                chunks: list[tuple[Chunk, ChunkItem | None]]) -> ExternalEdit:
    """What to keep to go back from `new` to `old`."""
    before, after = old.source.split("\n"), new.source.split("\n")
    hunks, i, j = [], 0, 0
    for a, b, n in unchanged_runs(before, after) + [(len(before), len(after), 0)]:
        if i < a or j < b:
            hunks.append(_Hunk(j, before[i:a], after[j:b]))
        i, j = a + n, b + n
    same = {id(item): chunk.id for chunk, item in chunks if item is not None}
    layout = []
    for item in old.chunks:
        c = item.chunk
        layout.append((c.kind, c.start, c.end, same.get(id(item), _Analysis(
            replace(item, chunk=None, suggestion_ids=[]),
            [old.suggestions[sid] for sid in item.suggestion_ids]))))
    return ExternalEdit(hunks, layout)


def undo_external_edit(document: Document) -> EditResult:
    """The document before the last edit: its text, its lines, and the suggestions the
    edit had removed, with their decisions.

    What the application did meanwhile in the parts that go back is lost (it was
    about words that are no longer there); the other parts stay as they are now.
    """
    edit = document.next_undo
    if not isinstance(edit, ExternalEdit):
        raise DocumentError("the last action is not an edit made in the external editor")
    lines = document.source.split("\n")
    for hunk in reversed(edit.hunks):                       # from the end: numbers stay valid
        lines[hunk.line:hunk.line + len(hunk.after)] = hunk.before
    source = "\n".join(lines)

    result = Document(source, [Chunk(i, kind, start, end, source[start:end])
                               for i, (kind, start, end, _) in enumerate(edit.chunks)],
                      document.doc_format)
    for item, (*_, known) in zip(result.chunks, edit.chunks):
        if isinstance(known, _Analysis):
            old, suggestions = known.item, known.suggestions
        else:
            old = document.chunks[known]
            suggestions = [document.suggestions[sid] for sid in old.suggestion_ids]
        item.state = "pending" if old.state == "analyzing" else old.state
        item.context_used, item.error, item.edited = old.context_used, old.error, old.edited
        for s in suggestions:
            item.suggestion_ids.append(s.id)
            result.suggestions[s.id] = replace(s, chunk_id=item.chunk.id)
    for item in result.chunks:
        item.stale = (item.edited and item.state != "pending") or (
            item.context_used is not None
            and item.context_used != result.context_for(item.chunk.id))
    position = next(i for i, entry in enumerate(document._undo) if entry is edit)
    result.continue_from(document, document._undo[:position])
    first = next((i for i, (a, b) in enumerate(zip(document.source + "\0", source + "\0"))
                  if a != b), 0)
    return EditResult(
        result,
        changed=[item.chunk.id for item, (*_, known) in zip(result.chunks, edit.chunks)
                 if isinstance(known, _Analysis) and item.chunk.kind == "text"
                 and (item.edited or item.state == "pending")],
        removed=[sid for sid in document.suggestions if sid not in result.suggestions],
        first_change=min(first, len(source)))
