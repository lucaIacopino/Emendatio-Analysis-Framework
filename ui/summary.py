"""Error summary: the open errors by chapter and section, with their line (D-67, D-75).

Only the errors still to decide: an accepted or ignored one disappears and
comes back with undo or revert. Errors on the same line have one row each, with
the line repeated. A click selects the error; a click on a title goes there.

Two presentations, chosen in View or in Settings:
- "tree": titles and errors indented by level (chapter, section, error);
- "list": everything on the left margin, a coloured dashed separator with the
  title of the chapter.
A format without headings gives a plain list of errors.
"""

from dataclasses import dataclass

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text
from textual.message import Message
from textual.widgets import OptionList
from textual.widgets.option_list import Option

from core.document import Document
from core.structure import Structure

SUMMARY_STYLES = ("tree", "list")
SUMMARY_NAME = "Error summary"          # provisional name (D-67, D-75)


@dataclass(frozen=True)
class Row:
    """One row: a title ("chapter", "section") or an error ("error")."""

    kind: str
    text: str
    position: int           # in the reference text
    sid: int | None = None
    line: int | None = None


def summary_rows(document: Document, structure: Structure) -> list[Row]:
    """The open errors in text order, under the titles they belong to.

    Titles without open errors are left out; a part without a title (text
    before the first heading or section) has no title row.
    """
    rows: list[Row] = []
    chapter = section = None
    pending = sorted((s.id for s in document.suggestions.values() if s.state == "pending"),
                     key=lambda i: (document.edit_of(i).start, i))
    for sid in pending:
        edit = document.edit_of(sid)
        here = structure.section_at(edit.start)
        if here.chapter != chapter:
            chapter = here.chapter
            top = structure.chapters[chapter]
            if top.title is not None:
                rows.append(Row("chapter", top.title, top.start))
        if here.index != section:
            section = here.index
            if here.title is not None:
                rows.append(Row("section", here.title, here.start))
        words = " ".join(document.source[edit.start:edit.end].split())
        rows.append(Row("error", words or f"+ {' '.join(edit.text.split())}", edit.start, sid,
                        document.lines.line_of(edit.start)))
    return rows


class SummaryList(OptionList, can_focus=False):
    """The sidebar. The keyboard moves between errors with the keys of the app."""

    DEFAULT_CSS = """
    SummaryList { width: 32; height: 1fr; border: round $primary; scrollbar-size-vertical: 1;
                  scrollbar-background: $surface; scrollbar-color: $foreground 20%;
                  text-wrap: nowrap; text-overflow: ellipsis; overflow-x: hidden; }
    SummaryList > .option-list--option { padding: 0; }
    """

    class Picked(Message):
        def __init__(self, row: Row):
            super().__init__()
            self.row = row

    def __init__(self, presentation: str = "tree", **kwargs):
        super().__init__(markup=False, **kwargs)
        self.presentation = presentation
        self.rows: list[Row] = []
        self.current: int | None = None

    def show(self, rows: list[Row], current: int | None, presentation: str | None = None) -> None:
        """Show `rows`, with the current error highlighted if it is still open."""
        self.presentation = presentation or self.presentation
        self.current = current
        count = sum(1 for row in rows if row.kind == "error")
        self.border_title = f"{SUMMARY_NAME} · {count} open"
        self.rows = rows
        self._fill()

    def _fill(self) -> None:
        scroll = self.scroll_y
        self.clear_options()
        width = self.scrollable_content_region.width or 28
        if self.rows:
            self.add_options(Option(self.label(row, width)) for row in self.rows)
        else:
            self.add_option(Option(Text("No open errors", "dim"), disabled=True))
        self.scroll_to(y=scroll, animate=False)
        self.highlighted = next((i for i, row in enumerate(self.rows)
                                 if row.sid is not None and row.sid == self.current), None)

    def label(self, row: Row, width: int) -> Text:
        """How a row is shown, in the chosen presentation."""
        theme = self.app.current_theme
        title = Style.parse(theme.primary)
        tree = self.presentation == "tree"
        if row.kind == "chapter":
            if tree:
                return Text(row.text, title + Style(bold=True))
            space = max(width - cell_len(row.text) - 4, 0)
            return Text(f"╌╌ {row.text} {'╌' * space}", title + Style(bold=True))
        if row.kind == "section":
            return Text(("  " if tree else "") + row.text, title)
        text = Text("    " if tree else "")
        text.append(f"L{row.line}".ljust(5), "dim")
        return text.append(row.text)

    def on_resize(self, event) -> None:
        self._fill()                                    # the dashes follow the width

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if event.option_index < len(self.rows):
            self.post_message(self.Picked(self.rows[event.option_index]))
