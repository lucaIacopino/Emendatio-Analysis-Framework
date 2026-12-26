"""The current text of a document: the reference text with the applied corrections (D-73).

The interface shows one text only, with the changes in place (D-67). This
module computes it once per change, together with what is needed to draw it:
- where every suggestion is in the current text;
- the conversion of positions between reference text and current text;
- for every line of the current text, the number of the reference line that
  starts there (D-66). A correction may add lines or remove them: a line that
  exists only in the current text has no number, so the numbers shown are always
  those of the reference text.
"""

from bisect import bisect_right
from dataclasses import dataclass

from core.document import APPLIED, Document
from core.lines import LineIndex


@dataclass(frozen=True)
class Mark:
    """A suggestion in the current text (start == end: nothing to underline)."""

    sid: int
    start: int
    end: int
    state: str


@dataclass(frozen=True)
class _Applied:
    start: int          # replaced words, in the reference text
    end: int
    new_start: int      # inserted words, in the current text
    new_end: int


class CurrentText:
    def __init__(self, document: Document):
        source = document.source
        self.reference = document.lines
        edits = {s.id: document.edit_of(s.id) for s in document.suggestions.values()
                 if s.anchored}
        applied = sorted((sid for sid in edits if document.suggestions[sid].state in APPLIED),
                         key=lambda sid: (edits[sid].start, edits[sid].end))
        pieces, self._applied, position, length = [], [], 0, 0
        spans = {}                                  # applied sid -> span in the current text
        for sid in applied:
            edit = edits[sid]
            pieces += [source[position:edit.start], edit.text]
            new_start = length + edit.start - position
            length = new_start + len(edit.text)
            self._applied.append(_Applied(edit.start, edit.end, new_start, length))
            spans[sid] = (new_start, length)
            position = edit.end
        pieces.append(source[position:])
        self.text = "".join(pieces)
        self.lines = LineIndex(self.text)
        self._starts = [a.start for a in self._applied]
        self._new_starts = [a.new_start for a in self._applied]

        self.marks: list[Mark] = []                 # in text order
        for sid, edit in edits.items():
            start, end = spans.get(sid) or self.span(edit.start, edit.end)
            self.marks.append(Mark(sid, start, end, document.suggestions[sid].state))
        # order of the reference text: two deletions next to each other are now at the
        # same position, but not in the same place
        self.marks.sort(key=lambda m: (edits[m.sid].start, edits[m.sid].end, m.sid))
        self.numbers = [self._number(line) for line in range(1, self.lines.count + 1)]

    # --- reference -> current ---------------------------------------------------
    def span(self, start: int, end: int) -> tuple[int, int]:
        """Where reference[start:end] is now. Words replaced by a correction give the
        words that took their place."""
        new_start = self._start(start)
        return new_start, new_start if start == end else max(new_start, self._end(end))

    def position(self, position: int) -> int:
        """Where the character at `position` of the reference text is now."""
        return self._start(position)

    def _start(self, position: int) -> int:
        i = bisect_right(self._starts, position) - 1
        if i < 0:
            return position
        a = self._applied[i]                        # the last one that starts here or before
        return a.new_end + position - a.end if a.end <= position else a.new_start

    def _end(self, position: int) -> int:
        i = bisect_right(self._starts, position) - 1
        while i >= 0:
            a = self._applied[i]
            if a.start < position <= a.end:
                return a.new_end
            if a.end < position:
                return a.new_end + position - a.end
            i -= 1                                  # it starts right at the end: not included
        return position

    # --- current -> reference ---------------------------------------------------
    def to_reference(self, position: int) -> int:
        """Reference position of a character of the current text (inside inserted
        words: where the replaced words start)."""
        i = bisect_right(self._new_starts, position) - 1
        if i < 0:
            return position
        a = self._applied[i]
        return a.start if position < a.new_end else a.end + position - a.new_end

    def _number(self, line: int) -> int | None:
        """Reference line that starts where `line` of the current text starts."""
        start = self.lines.start_of(line)
        i = bisect_right(self._new_starts, start) - 1
        if i >= 0:
            a = self._applied[i]
            if a.new_start < start < a.new_end:
                return None                         # a newline written by the correction
            if start < a.new_end and self.text[a.new_end - 1] == "\n":
                return None                         # whole lines added before this one
        position = self.to_reference(start)
        number = self.reference.line_of(position)
        return number if self.reference.start_of(number) == position else None
