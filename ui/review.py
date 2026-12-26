"""The review pane: line numbers | text | suggestions, on the same lines (D-67, D-73).

One widget draws the three columns, so that they cannot get out of step: a
suggestion starts on the row of its words, and scrolling moves everything.
Only the visible rows are drawn (Textual's line API): a whole thesis is as fast
as a page.

- text: the current text (accepted changes in place), soft-wrapped, with the
  markup in muted colours and the suggestions in the colours of D-45;
- numbers: the hard line of the reference text, on the first row of each line
  only (D-66);
- suggestions: one row each, except the current one, which is open with its
  details and explanation. If a column of suggestions is longer than its
  text, the next line *with suggestions* starts lower; lines without
  suggestions never move.

The widget knows the document but takes no decision: it shows a state and
tells the app what was clicked.
"""

from bisect import bisect_right
from dataclasses import dataclass, field

from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from core.current import CurrentText, Mark
from core.document import APPLIED, Document
from core.spaces import on_one_line
from ui.looks import HIGHLIGHT, SYNTAX
from ui.syntax import syntax_spans
from ui.wrap import displayable, wrap_line

SEPARATOR = " │ "
SYMBOLS = {"pending": "●", "accepted": "✓", "edited": "✓", "rejected": "–"}
STATE_NAMES = {"pending": "to decide", "accepted": "accepted", "edited": "edited by you",
               "rejected": "ignored"}


@dataclass(frozen=True)
class Notice:
    """A message about a part of the text, shown in the suggestions column."""

    position: int       # in the reference text
    text: str
    kind: str = "info"  # "info", "warning" or "error"


@dataclass
class Entry:
    """Something in the suggestions column, tied to a position of the current text."""

    position: int
    rows: list[Text]
    sid: int | None = None
    top: int = 0        # first row on the canvas, set by the layout


@dataclass
class Layout:
    """Rows of the canvas, for a given width."""

    rows: list[tuple[int, int, int] | None] = field(default_factory=list)  # line, start, end
    tops: list[int] = field(default_factory=list)       # canvas row where each line starts
    side: dict[int, tuple[Entry, int]] = field(default_factory=dict)       # row -> entry, its row


class ReviewView(ScrollView, can_focus=False):
    """Line numbers, text and suggestions of one document."""

    ALLOW_SELECT = False
    COMPONENT_CLASSES = {"review--cursor", "review--number", "review--number-current",
                         "review--separator", "review--dim", "review--warning",
                         "review--error", "review--accent"}
    DEFAULT_CSS = """
    ReviewView { height: 1fr; overflow-x: hidden; scrollbar-gutter: stable;
                 scrollbar-size-vertical: 1; scrollbar-background: $surface;
                 scrollbar-background-hover: $surface; scrollbar-color: $foreground 20%; }
    ReviewView > .review--cursor { background: $primary 8%; }
    ReviewView > .review--number { color: $foreground 35%; }
    ReviewView > .review--number-current { color: $primary; text-style: bold; }
    ReviewView > .review--separator { color: $foreground 20%; }
    ReviewView > .review--dim { color: $foreground 55%; }
    ReviewView > .review--warning { color: $warning; }
    ReviewView > .review--error { color: $error; }
    ReviewView > .review--accent { color: $primary; }
    """

    class Clicked(Message):
        """A suggestion (its words or its entry), or a place in the text."""

        def __init__(self, sid: int | None, position: int | None):
            super().__init__()
            self.sid, self.position = sid, position     # position: in the reference text

    def __init__(self, document: Document, doc_format: str, mode: str,
                 show_numbers: bool = True, **kwargs):
        super().__init__(**kwargs)
        self.document, self.doc_format = document, doc_format
        self.mode, self.show_numbers = mode, show_numbers
        self.current: int | None = None         # current suggestion
        self.cursor = 0                         # position in the reference text
        self.notices: list[Notice] = []
        self.text = CurrentText(document)
        self.layout_ = Layout()
        self._syntax: list[tuple[int, int, str]] = []
        self._syntax_of: str | None = None      # the text self._syntax was computed for
        self._strips: dict[int, Strip] = {}     # visible rows already drawn
        self._wraps: dict[tuple[str, int], list[tuple[int, int]]] = {}
        self._styles: dict[int, list[tuple[int, int, Style]]] = {}
        self._cursor_line = 1
        self._width = 0
        self._height = 0

    # --- state ------------------------------------------------------------------
    def update_view(self) -> None:
        """Draw again after any change (decision, analysis, selection, options)."""
        self.text = CurrentText(self.document)
        if self.text.text != self._syntax_of:
            self._syntax_of = self.text.text
            self._syntax = syntax_spans(self.text.text, self.doc_format)
        self._arrange()

    def mark_of(self, sid: int | None) -> Mark | None:
        return next((m for m in self.text.marks if m.sid == sid), None)

    @property
    def cursor_line(self) -> int:
        """Line of the current text with the current suggestion, or the cursor."""
        mark = self.mark_of(self.current)
        position = mark.start if mark else self.text.position(self.cursor)
        return self.text.lines.line_of(min(position, len(self.text.text)))

    # --- columns ----------------------------------------------------------------
    @property
    def columns(self) -> tuple[int, int, int]:
        """Width of numbers, text and suggestions."""
        width = max(self.scrollable_content_region.width, 1)
        numbers = len(str(self.document.lines.count)) + 2 if self.show_numbers else 0
        free = max(width - numbers - len(SEPARATOR), 2)
        side = min(max(free * 2 // 5, 20), free // 2, 64)
        return numbers, free - side, side

    def on_resize(self, event) -> None:
        if event.size.width != self._width:             # the text wraps differently
            self._width = event.size.width
            keep = self._screen_row(self.current)
            self._arrange()
            self._restore(self.current, keep)
        elif event.size.height < self._height:         # e.g. the bottom bar took a row
            top, bottom = self._current_rows()
            y = self.scroll_target_y
            if top >= y and bottom < y + self._height:  # it was all visible: it stays so
                self.scroll_to(y=max(y, min(top, bottom - event.size.height + 1)),
                               animate=False)
        self._height = event.size.height

    # --- layout -----------------------------------------------------------------
    def _wrap(self, text: str, width: int) -> list[tuple[int, int]]:
        key = (text, width)
        if key not in self._wraps:
            self._wraps[key] = wrap_line(text, width)
        return self._wraps[key]

    def _arrange(self) -> None:
        """Place every row of the text and of the suggestions."""
        if self.scrollable_content_region.width <= 0:   # not on the screen yet:
            return                                      # on_resize will call again
        _, width, side_width = self.columns
        lines, layout = self.text.lines, Layout()
        entries: dict[int, list[Entry]] = {}
        for entry in self._entries(side_width):
            entries.setdefault(lines.line_of(entry.position), []).append(entry)
        if len(self._wraps) > 4 * lines.count + 1000:   # rows of old texts and widths
            self._wraps.clear()
        side_end = 0                                    # first free row of the side column
        for line in range(1, lines.count + 1):
            start = lines.start_of(line)
            rows = self._wrap(displayable(lines.text_of(line)), width)
            here = entries.get(line, [])
            if here:
                first = self._row_in(rows, here[0].position - start)
                while len(layout.rows) + first < side_end:
                    layout.rows.append(None)            # leave room to the entries above
            top = len(layout.rows)
            layout.tops.append(top)
            for entry in here:
                entry.top = max(top + self._row_in(rows, entry.position - start), side_end)
                for i in range(len(entry.rows)):
                    layout.side[entry.top + i] = (entry, i)
                side_end = entry.top + len(entry.rows)
            layout.rows += [(line, a, b) for a, b in rows]
        layout.rows += [None] * (side_end - len(layout.rows))
        self.layout_ = layout
        self._styles = self._text_styles()
        self._cursor_line = self.cursor_line
        self._strips.clear()
        self.virtual_size = Size(self.scrollable_content_region.width, len(layout.rows))
        self.refresh()

    @staticmethod
    def _row_in(rows: list[tuple[int, int]], column: int) -> int:
        return max(bisect_right([a for a, _ in rows], column) - 1, 0)

    def row_of(self, position: int) -> int:
        """Canvas row of a position of the current text."""
        line = self.text.lines.line_of(min(position, len(self.text.text)))
        rows = self._wrap(displayable(self.text.lines.text_of(line)), self.columns[1])
        return self.layout_.tops[line - 1] + \
            self._row_in(rows, position - self.text.lines.start_of(line))

    # --- the suggestions column --------------------------------------------------
    def _entries(self, width: int) -> list[Entry]:
        """Notices and suggestions, in text order."""
        entries = [Entry(self.text.position(n.position), self._notice_rows(n, width))
                   for n in self.notices]
        for number, mark in enumerate(self.text.marks, start=1):
            rows = self._open_rows(mark, number, width) if mark.sid == self.current \
                else [self._closed_row(mark, width)]
            entries.append(Entry(mark.start, rows, mark.sid))
        return sorted(entries, key=lambda e: e.position)        # stable: notices first

    def _change(self, sid: int) -> tuple[str, str]:
        """(words that change, new words), on one line."""
        edit = self.document.edit_of(sid)
        old = self.document.source[edit.start:edit.end]
        return " ".join(old.split()), " ".join(edit.text.split())

    def _closed_row(self, mark: Mark, width: int) -> Text:
        old, new = self._change(mark.sid)
        hl = HIGHLIGHT[self.mode]
        blocked = bool(self.document.blocked_by(mark.sid))
        row = Text("⊘ " if blocked else f"{SYMBOLS[mark.state]} ", no_wrap=True)
        if mark.state == "pending":
            row.stylize(Style(color=Style.parse(hl["pending"]).color))
            row.append(old or "(add)")
            row.append(" → ", self._style("review--dim"))
            row.append(new or "(delete)", hl["applied"])
        elif mark.state == "rejected":
            row.append(f"{old or '(nothing)'} kept", hl["kept"])
        else:
            row.append(f"{old or '(added)'} → {new or '(deleted)'}")
            row.stylize(self._style("review--dim"))
        return self._fit(row, width, mark.sid)

    def _open_rows(self, mark: Mark, number: int, width: int) -> list[Text]:
        item = self.document.suggestions[mark.sid]
        suggestion, hl, dim = item.suggestion, HIGHLIGHT[self.mode], self._style("review--dim")
        head = Text(f"{number}/{len(self.text.marks)} · {suggestion.category.replace('_', ' ')}"
                    f" · {suggestion.severity} · {STATE_NAMES[mark.state]}", dim)
        change = Text()
        change.append(displayable(" ".join(suggestion.original.split())), hl["accepted"])
        change.append("  →  ")
        new = item.edited_text if mark.state == "edited" else suggestion.replacement
        change.append(displayable(" ".join(new.split())) or "(delete)", hl["applied"])
        parts = [change, head, Text(displayable(suggestion.explanation))]
        blockers = self.document.blocked_by(mark.sid)
        if blockers:
            names = ", ".join(repr(on_one_line(self.document.suggestions[b].suggestion.original))
                              for b in blockers)
            parts.append(Text("Blocked: it changes the same words as the accepted suggestion "
                              f"{names}.", self._style("review--error")))
        rows = [row for part in parts for row in self._wrapped(part, width - 2)]
        bar = Style(color=self._style("review--accent").color)
        return [self._fit(Text.assemble(("▌ ", bar), row), width, mark.sid) for row in rows]

    def _notice_rows(self, notice: Notice, width: int) -> list[Text]:
        style = self._style({"info": "review--dim"}.get(notice.kind, f"review--{notice.kind}"))
        return [self._fit(row, width) for row in
                self._wrapped(Text(displayable(notice.text), style), width)]

    @staticmethod
    def _wrapped(text: Text, width: int) -> list[Text]:
        rows = [text[a:b] for a, b in wrap_line(text.plain, width)]
        for row in rows:
            row.rstrip()                                # spaces hanging over the edge
        return rows

    @staticmethod
    def _fit(row: Text, width: int, sid: int | None = None) -> Text:
        """Exactly `width` cells; the whole row is clickable if it is a suggestion."""
        row = row.copy()
        row.truncate(width, overflow="ellipsis", pad=True)
        if sid is not None:
            row.stylize(Style.from_meta({"suggestion": sid}))
        return row

    # --- colours of the text -----------------------------------------------------
    def _style(self, component: str) -> Style:
        """Colour of a component class, without its background."""
        return Style(color=self.get_component_rich_style(component).color,
                     bold=self.get_component_rich_style(component).bold)

    def _text_styles(self) -> dict[int, list[tuple[int, int, Style]]]:
        """line -> [(start column, end column, style)]: markup first, suggestions on
        top, the current suggestion last."""
        styles: dict[int, list[tuple[int, int, Style]]] = {}
        lines = self.text.lines

        def add(start: int, end: int, style: Style) -> None:
            if start >= end:
                return
            first, last = lines.lines_of(start, end)
            for line in range(first, last + 1):
                offset = lines.start_of(line)
                styles.setdefault(line, []).append(
                    (max(start - offset, 0), min(end, lines.end_of(line)) - offset, style))

        syntax = {kind: Style.parse(style) for kind, style in SYNTAX[self.mode].items()}
        for start, end, kind in self._syntax:
            add(start, end, syntax[kind])
        hl = {name: Style.parse(style) for name, style in HIGHLIGHT[self.mode].items()}
        by_state = {"pending": hl["pending"], "rejected": hl["kept"]}
        # over the same words: what was applied wins over what is blocked by it
        for mark in sorted(self.text.marks, key=lambda m: (m.sid == self.current,
                                                           m.state in APPLIED)):
            end = mark.end
            if mark.sid == self.current:
                style = {"pending": hl["current_original"], "rejected": hl["current_kept"]}.get(
                    mark.state, hl["current_applied"])
            else:
                style = by_state.get(mark.state, hl["applied"])
            if mark.start == mark.end and (mark.sid == self.current
                                           or mark.state not in APPLIED):
                # nothing to underline (words added or deleted): mark the next character
                end = min(mark.start + 1, len(self.text.text))
            add(mark.start, end, style + Style.from_meta({"suggestion": mark.sid}))
        return styles

    # --- drawing -------------------------------------------------------------------
    def notify_style_update(self) -> None:
        super().notify_style_update()                   # new look or theme
        self._strips.clear()

    def render_line(self, y: int) -> Strip:
        row = y + self.scroll_offset.y
        if row not in self._strips:
            self._strips[row] = self._draw(row)
        return self._strips[row]

    def _draw(self, row: int) -> Strip:
        numbers, width, side_width = self.columns
        base = self.rich_style
        cursor = Style(bgcolor=self.get_component_rich_style("review--cursor").bgcolor)
        separator = self._style("review--separator")
        number, text, tint = "", Text(), Style()
        if row < len(self.layout_.rows) and self.layout_.rows[row] is not None:
            line, start, end = self.layout_.rows[row]
            content = displayable(self.text.lines.text_of(line))
            text = Text(content[start:end], no_wrap=True)
            for a, b, style in self._styles.get(line, []):
                if a < end and b > start:
                    text.stylize(style, max(a - start, 0), b - start)
            if line == self._cursor_line:
                tint = cursor
            if start == 0 and self.text.numbers[line - 1] is not None:
                number = str(self.text.numbers[line - 1])
        text.truncate(width, overflow="crop", pad=True)
        parts = []
        if numbers:
            style = self._style("review--number-current" if tint.bgcolor else "review--number")
            parts.append(Text(number.rjust(numbers - 1) + " ", style + tint))
        text.stylize_before(tint)
        parts += [text, Text(SEPARATOR, separator)]
        entry, i = self.layout_.side.get(row, (None, 0))
        parts.append(entry.rows[i] if entry else Text(" " * side_width))
        console = self.app.console
        segments = []
        for part in parts:
            # Text.render leaves out the style of a text that has no other styles
            segments += Segment.apply_style(part.render(console, end=""),
                                            console.get_style(part.style or "none"))
        return Strip(Segment.apply_style(segments, base)).crop_extend(
            0, max(self.scrollable_content_region.width, 1), base)

    # --- scrolling -------------------------------------------------------------------
    def _screen_row(self, sid: int | None) -> int | None:
        """Row of a suggestion on the screen, None if it is not visible."""
        mark = self.mark_of(sid)
        if mark is None or not self.layout_.tops:
            return None
        row = self.row_of(mark.start) - round(self.scroll_y)
        return row if 0 <= row < self.size.height else None

    def _restore(self, sid: int | None, screen_row: int | None) -> None:
        if screen_row is not None and (mark := self.mark_of(sid)) is not None:
            self.scroll_to(y=self.row_of(mark.start) - screen_row, animate=False)

    def select(self, sid: int | None, cursor: int) -> None:
        """Make `sid` the current suggestion (or just move the cursor): its words and
        its explanation become visible, moving the text as little as possible."""
        keep = self._screen_row(sid)
        self.current, self.cursor = sid, cursor
        self.update_view()
        if self.size.height == 0:                       # not on the screen yet
            return
        self._restore(sid, keep)                        # the explanation opens in place
        self.show_rows(*self._current_rows())

    def _current_rows(self) -> tuple[int, int]:
        """First and last row of the current suggestion: its words, its explanation."""
        mark = self.mark_of(self.current)
        top = self.row_of(mark.start if mark else self.text.position(self.cursor))
        for entry, _ in self.layout_.side.values():
            if self.current is not None and entry.sid == self.current:
                return top, entry.top + len(entry.rows) - 1
        return top, top

    def show_rows(self, top: int, bottom: int) -> None:
        """Scroll only if the rows are not all visible; then put them at one third."""
        height, y = self.size.height, self.scroll_target_y
        if top >= y and bottom < y + height:
            return
        self.scroll_to(y=max(top - min(height // 3, max(height - (bottom - top + 1), 0)), 0),
                       animate=False)

    def scroll_to_position(self, position: int) -> None:
        """Bring a position of the reference text to the top of the pane."""
        self.scroll_to(y=self.row_of(self.text.position(position)), animate=False)

    # --- mouse -------------------------------------------------------------------------
    def on_click(self, event) -> None:
        sid = event.style.meta.get("suggestion") if event.style else None
        position = None
        row = event.y + self.scroll_offset.y
        if sid is None and row < len(self.layout_.rows) and self.layout_.rows[row]:
            line, start, _ = self.layout_.rows[row]
            position = self.text.to_reference(self.text.lines.start_of(line) + start)
        if sid is not None or position is not None:
            self.post_message(self.Clicked(sid, position))
