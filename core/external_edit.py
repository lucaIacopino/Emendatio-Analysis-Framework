"""A new version of the text, written in an external editor (D-68, D-76, D-77).

The editor receives the *current* text (accepted corrections included) and may
change anything. `apply_external_edit` compares the two versions line by line
(difflib) and builds a new Document:

- what comes out of the editor is exactly the new current text;
- lines not changed keep everything: their suggestions, open or decided, move
  with them, and a decision can still be undone or reverted;
- a suggestion that touches a changed line is removed: the author has just
  rewritten that line. If it was applied, its words stay as the author left them;
- the chunks with changed lines are cut again (only there) and must be
  analyzed again; the others keep their analysis.

To keep the decisions revertible, the reference text of the new document has
the original words where a kept correction is applied: as before, reference
text + applied corrections = current text.
"""

from bisect import bisect_right
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from typing import Callable

from core.chunking import Chunk, code_spans
from core.current import CurrentText
from core.document import APPLIED, ChunkItem, Document
from core.lines import LineIndex

Chunker = Callable[[str], list[Chunk]]


@dataclass
class EditResult:
    """The new document and what happened to the old one."""

    document: Document
    changed: list[int]          # chunks to analyze: they have changed lines
    removed: list[int]          # ids of the suggestions removed with their lines
    first_change: int           # where the first difference is, in the new reference text


@dataclass(frozen=True)
class _Piece:
    """A piece of the new reference text; `old` = where it was in the old one."""

    text: str
    old: int | None


def unchanged_lines(old: list[str], new: list[str]) -> list[tuple[int, int, int]]:
    """Runs of equal lines: (first in old, first in new, how many), 0-based."""
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    middle = SequenceMatcher(None, old[head:len(old) - tail], new[head:len(new) - tail],
                             autojunk=False)
    runs = [(0, 0, head)] if head else []
    runs += [(a + head, b + head, n) for a, b, n in middle.get_matching_blocks() if n]
    return runs + ([(len(old) - tail, len(new) - tail, tail)] if tail else [])


class _Runs:
    """The unchanged lines as spans of characters: (start, end, start in the new text)."""

    def __init__(self, old: str, new: str):
        a, b = LineIndex(old), LineIndex(new)
        self.spans = []
        for i, j, n in unchanged_lines([a.text_of(k + 1) for k in range(a.count)],
                                       [b.text_of(k + 1) for k in range(b.count)]):
            self.spans.append((a.start_of(i + 1), a.end_of(i + n), b.start_of(j + 1)))

    def contain(self, start: int, end: int) -> bool:
        """True if old[start:end] has only unchanged lines, next to each other."""
        return any(s <= start and end <= e for s, e, _ in self.spans)


def _pieces(document: Document, current: CurrentText, runs: _Runs, new: str,
            kept: set[int]) -> list[_Piece]:
    """The new reference text: the new text, with the original words back where a
    kept correction is applied."""
    applied = [(m.start, m.end, m.sid) for m in current.marks if m.state in APPLIED]
    pieces, done = [], 0                                    # done: position in `new`
    for start, end, new_start in runs.spans:
        pieces.append(_Piece(new[done:new_start], None))    # written by the author
        position = start
        for a, b, sid in applied:
            if sid not in kept or not (start <= a and b <= end):
                continue
            pieces += _copied(current, position, a, applied, kept)
            edit = document.edit_of(sid)
            pieces.append(_Piece(document.source[edit.start:edit.end], edit.start))
            position = b
        pieces += _copied(current, position, end, applied, kept)
        done = new_start + end - start
    pieces.append(_Piece(new[done:], None))
    return [p for p in pieces if p.text]


def _copied(current: CurrentText, start: int, end: int, applied, kept) -> list[_Piece]:
    """current.text[start:end] with its old positions; the words of a correction
    that is not kept become plain text of the author."""
    pieces = []
    for a, b, sid in applied:
        if sid in kept or b <= start or a >= end:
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


def _new_chunks(document: Document, source: str, moves: _Moves,
                chunker: Chunker) -> list[tuple[Chunk, ChunkItem | None]]:
    """Chunks of the new reference text, each with its old item if it did not change."""
    kept = []
    for item in document.chunks:
        chunk = item.chunk
        span = moves.span(chunk.start, chunk.end)
        # lines written right above or below make its paragraph a different one
        if span is not None and (chunk.kind == "code" or _joined(source, *span) ==
                                 _joined(document.source, chunk.start, chunk.end)):
            kept.append((*span, item))
    result, position = [], 0
    for start, end, item in kept + [(len(source), len(source), None)]:
        for chunk in chunker(source[position:start]):       # only what is between them
            result.append((chunk.kind, position + chunk.start, position + chunk.end, None))
        if item is not None:
            result.append((item.chunk.kind, start, end, item))
        position = end
    if [(s, e) for kind, s, e, _ in result if kind == "code"] != code_spans(source):
        # a code block opened or closed in the editor changes what follows: cut again
        old = {(s, e, item.chunk.kind): item for s, e, item in kept}
        result = [(c.kind, c.start, c.end, old.get((c.start, c.end, c.kind)))
                  for c in chunker(source)]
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

    runs = _Runs(current.text, new_text)
    anchored = [s for s in document.suggestions.values() if s.anchored]
    marks, kept = {m.sid: m for m in current.marks}, set()
    for s in anchored:                      # its quote and its changed words, both untouched
        chunk_start = document.chunks[s.chunk_id].chunk.start
        start, end = current.span(chunk_start + s.anchor.start, chunk_start + s.anchor.end)
        if runs.contain(min(start, marks[s.id].start), max(end, marks[s.id].end)):
            kept.add(s.id)

    while True:
        pieces = _pieces(document, current, runs, new_text, kept)
        source, moves = "".join(p.text for p in pieces), _Moves(pieces)
        chunks = _new_chunks(document, source, moves, chunker)
        places = _places(document, kept, moves, chunks)
        lost = {sid for sid in kept - places.keys()
                if document.suggestions[sid].state in APPLIED}
        if not lost:
            break
        kept -= lost        # an applied one that has no place any more: only its words stay

    result = _build(document, source, chunks, places)
    first = next(i for i, (a, b) in enumerate(zip(current.text + "\0", new_text + "\0"))
                 if a != b)
    position = CurrentText(result).to_reference(min(first, len(new_text)))
    return EditResult(
        result,
        changed=[c.id for c, item in chunks if item is None and c.kind == "text"],
        removed=[s.id for s in anchored if s.id not in result.suggestions],
        first_change=min(position, len(source)))


def _places(document: Document, kept: set[int], moves: _Moves,
            chunks: list[tuple[Chunk, ChunkItem | None]]) -> dict[int, tuple[int, int, int]]:
    """sid -> (new chunk, start, end in it), for the suggestions that still have a place."""
    starts, places = [c.start for c, _ in chunks], {}
    for sid in sorted(kept):
        s = document.suggestions[sid]
        chunk_start = document.chunks[s.chunk_id].chunk.start
        span = moves.span(chunk_start + s.anchor.start, chunk_start + s.anchor.end)
        i = bisect_right(starts, span[0]) - 1 if span else -1
        if i >= 0 and span[1] <= chunks[i][0].end and chunks[i][0].kind == "text":
            places[sid] = (i, span[0] - chunks[i][0].start, span[1] - chunks[i][0].start)
    return places


def _build(document: Document, source: str, chunks: list[tuple[Chunk, ChunkItem | None]],
           places: dict[int, tuple[int, int, int]]) -> Document:
    """The new Document, with the state that is still valid."""
    new = Document(source, [chunk for chunk, _ in chunks])
    ids: dict[int, list[int]] = {}
    for item in document.chunks:                            # same order as before
        for sid in item.suggestion_ids:
            if sid in places:
                ids.setdefault(places[sid][0], []).append(sid)
    for (chunk, old), item in zip(chunks, new.chunks):
        item.suggestion_ids = ids.get(chunk.id, [])
        for sid in item.suggestion_ids:
            s = document.suggestions[sid]
            _, start, end = places[sid]
            new.suggestions[sid] = replace(
                s, chunk_id=chunk.id, anchor=replace(s.anchor, start=start, end=end),
                pinned=s.pinned or old is None)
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
    new.continue_from(document, [entry for entry in document._undo
                                 if entry.suggestion_id in new.suggestions])
    return new
