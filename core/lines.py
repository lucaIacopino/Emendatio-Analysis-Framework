"""Hard lines: numbering of the source text (D-66).

A hard line ends with a newline of the source file; the wrapping done by the
interface is display only and never changes a number. Lines are numbered from 1
over the whole document, exactly as an external editor does (`vim +18`):
- only "\\n" ends a line (form feeds or Unicode separators do not, unlike
  str.splitlines);
- a newline at the very end of the file does not open one more line.

Positions are characters from the beginning of the text (0-based), the same
used by chunks, anchors and edits.
"""

from bisect import bisect_right


class LineIndex:
    """Conversion between positions and hard lines of one text."""

    def __init__(self, text: str):
        self.text = text
        starts = [0]
        newline = text.find("\n")
        while newline != -1:
            starts.append(newline + 1)
            newline = text.find("\n", newline + 1)
        if len(starts) > 1 and starts[-1] == len(text):
            starts.pop()                      # final newline: no extra empty line
        self._starts = starts

    @property
    def count(self) -> int:
        """Number of lines (an empty text has one, empty, like in an editor)."""
        return len(self._starts)

    def line_of(self, position: int) -> int:
        """Line that contains the character at `position` (a newline belongs to
        the line it ends; the end of the text belongs to the last line)."""
        if not 0 <= position <= len(self.text):
            raise ValueError(f"position {position} is outside the text")
        return bisect_right(self._starts, position)

    def start_of(self, line: int) -> int:
        """Position of the first character of `line`."""
        self._check(line)
        return self._starts[line - 1]

    def end_of(self, line: int) -> int:
        """Position after the last character of `line`, its newline excluded."""
        self._check(line)
        if line < self.count:
            return self._starts[line] - 1
        return len(self.text) - self.text.endswith("\n")

    def text_of(self, line: int) -> str:
        """The content of `line`, without its newline."""
        return self.text[self.start_of(line):self.end_of(line)]

    def lines_of(self, start: int, end: int) -> tuple[int, int]:
        """First and last line touched by text[start:end] (end excluded).

        An empty span (an insertion point) is on the line of its position.
        """
        if end < start:
            raise ValueError(f"empty span with end {end} before start {start}")
        return self.line_of(start), self.line_of(max(start, end - 1))

    def numbered(self, start: int, end: int) -> list[tuple[int, str]]:
        """The lines of text[start:end] with their numbers in the whole document.

        Lines cut by the span keep their number and only the part inside it:
        this is how a unit sent for analysis carries its own line numbers.
        """
        first, last = self.lines_of(start, end)
        return [(n, self.text[max(start, self.start_of(n)):min(end, self.end_of(n))])
                for n in range(first, last + 1)]

    def _check(self, line: int) -> None:
        if not 1 <= line <= self.count:
            raise ValueError(f"line {line} does not exist (1-{self.count})")
