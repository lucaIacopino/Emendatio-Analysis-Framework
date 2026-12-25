"""What the user sees in the review pane, as text (helpers for the UI tests)."""

from ui.review import SEPARATOR, ReviewView


def canvas(app) -> list[tuple[str, str, str]]:
    """Every row of the review pane, visible or not: (number, text, suggestion)."""
    view = app.query_one(ReviewView)
    numbers, _, side = view.columns
    rows = []
    for y in range(len(view.layout_.rows)):
        line = view._draw(y).text.rstrip("\n")
        left, right = line.rsplit(SEPARATOR, 1)
        rows.append((left[:numbers].strip(), left[numbers:].rstrip(), right.rstrip()))
    return rows


def pane_text(app) -> str:
    """The text column, soft wrapping undone inside each line."""
    view = app.query_one(ReviewView)
    lines = {}
    for row, (_, text, _) in zip(view.layout_.rows, canvas(app)):
        if row is not None:
            lines.setdefault(row[0], []).append(text)
    return "\n".join(" ".join(parts) for parts in lines.values())


def side_text(app) -> str:
    """The suggestions column in one line, without the bar of the open suggestion."""
    return " ".join(" ".join(side.lstrip("▌ ") for _, _, side in canvas(app)).split())


def summary_text(app) -> list[str]:
    """The rows of the error summary."""
    from ui.summary import SummaryList
    summary = app.query_one(SummaryList)
    return [summary.label(row, 30).plain for row in summary.rows]


def style_of(app, words: str):
    """Rich style of `words` in the text column (their first character)."""
    view = app.query_one(ReviewView)
    numbers, _, _ = view.columns
    for y in range(len(view.layout_.rows)):
        strip = view._draw(y)
        column = strip.text.split(SEPARATOR)[0].find(words)
        if column >= numbers:
            position = 0
            for segment in strip:
                if position <= column < position + len(segment.text):
                    return segment.style
                position += len(segment.text)
    raise AssertionError(f"{words!r} is not in the text")


async def click_words(pilot, app, words: str, column: str = "text") -> None:
    """Click in the middle of `words`, in the text or in the suggestions column."""
    view = app.query_one(ReviewView)
    numbers, text, _ = view.columns
    for y, row in enumerate(canvas(app)):
        x = row[1 if column == "text" else 2].find(words)
        if x >= 0:
            start = numbers if column == "text" else numbers + text + len(SEPARATOR)
            await pilot.click(view, offset=(start + x + len(words) // 2,
                                            y - view.scroll_offset.y))
            await pilot.pause()
            return
    raise AssertionError(f"{words!r} is not in the {column} column")
