"""Soft wrapping of one hard line, for display only (D-66, D-73)."""

import re

from rich.cells import cell_len

_TOKENS = re.compile(r"\s+|\S+")


def displayable(text: str) -> str:
    """The text with every control character replaced by one visible character.

    One for one, so positions do not change: a tab becomes a space, anything
    else that would disturb the terminal a dot.
    """
    return "".join(c if c.isprintable() else " " if c in "\t\u00a0\u2028\u2029" else "·"
                   for c in text) if not text.isprintable() else text


def wrap_line(text: str, width: int) -> list[tuple[int, int]]:
    """(start, end) of the rows of `text` on `width` cells, broken between words.

    The rows cover the whole line; the spaces at the end of a row may hang
    outside the width (they are cut when drawn). A word longer than a row is
    split. An empty line has one empty row.
    """
    width = max(width, 1)
    if cell_len(text) <= width:
        return [(0, len(text))]
    rows, start, used = [], 0, 0
    for match in _TOKENS.finditer(text):
        token = match.group()
        size = cell_len(token)
        if token.isspace() or used + size <= width:
            used += size                            # spaces may hang over the edge
            continue
        if match.start() > start:
            rows.append((start, match.start()))
            start, used = match.start(), 0
        if size > width:                            # a word longer than the row
            for i in range(match.start(), match.end()):
                cell = cell_len(text[i])
                if used + cell > width and i > start:
                    rows.append((start, i))
                    start, used = i, 0
                used += cell
        else:
            used = size
    rows.append((start, len(text)))
    return rows
