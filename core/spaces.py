"""The white space of the file is kept when a correction is applied (D-97).

The model reads a text wrapped on many lines and quotes it on one: "we did not
measured", while the file has "we did not⏎measured". The quote is the same text, and
so is the correction, but written in the file as it is it would join two lines and
move the number of all the following ones (D-66).

A replacement is compared word by word with the text it takes the place of: where the
two have the same point between two words, the white space of the file is kept, line
breaks and indentation included.
"""

import re
from difflib import SequenceMatcher

from llm.schema import Suggestion

_LINE_BREAK = re.compile(r"[^\S\n]*\n\s*")


def _split(text: str) -> tuple[list[str], list[str]]:
    """Words, and the spaces around them: spaces[i] is before words[i], the last one
    is at the end. "a  b" -> ["a", "b"], ["", "  ", ""]."""
    pieces = re.split(r"(\S+)", text)
    return pieces[1::2], pieces[::2]


def find_words(text: str, fragment: str) -> list[tuple[int, int]]:
    """(start, end) of every place of `text` with the words of `fragment`, whatever the
    white space between them."""
    words = fragment.split()
    if not words:
        return []
    pattern = r"\s+".join(map(re.escape, words))
    return [(m.start(), m.end(1)) for m in re.finditer(f"(?=({pattern}))", text)]


def on_one_line(text: str) -> str:
    """`text` as it is shown where there is one line only."""
    return _LINE_BREAK.sub(" ", text)


def _same_points(old: list[str], old_spaces: list[str],
                 new: list[str], new_spaces: list[str]) -> dict[int, list[int]]:
    """For each space of `new` (before word j) the spaces of `old` at the same point. Words
    taken away leave their spaces to the next word, so a line break is not lost; if the
    changed words have a line break on both sides, it is the same one, not a second."""
    points: dict[int, list[int]] = {}
    same_break: dict[int, int] = {}
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag != "equal":
            # added words have no space of their own in `old`: the one of the next word
            after = tag == "insert" and "\n" not in new_spaces[j2]
            same_break.update(zip(
                [i for i in range(i1, i2 + after) if "\n" in old_spaces[i]],
                [j for j in range(j1, j2) if "\n" in new_spaces[j]]))
        for i in range(i1, i2):
            # as many words: one to one; else in proportion, towards the next word
            j = j1 + -(-(i - i1) * (j2 - j1) // (i2 - i1))
            # not after the last word: what follows in the file has its own space
            points.setdefault(same_break.get(i, min(j, max(len(new) - 1, 0))), []).append(i)
    points.setdefault(same_break.get(len(old), len(new)), []).append(len(old))
    return points


def keep_spaces(found: str, quote: str, replacement: str) -> str:
    """`replacement` with the white space of `found`, the text of the file it replaces;
    `quote` is that text as it was quoted.

    The spaces of the replacement are used in two cases only: at a point that is not in
    the file (between added words), and where the quote had the right number of spaces
    and the replacement has another one, on the same line: then the spaces are the
    error to correct ("the  cache" -> "the cache").
    """
    old, old_spaces = _split(found)
    new, new_spaces = _split(replacement)
    quoted, quoted_spaces = _split(quote)
    for j, points in _same_points(old, old_spaces, new, new_spaces).items():
        broken = [i for i in points if "\n" in old_spaces[i]]
        i = broken[0] if broken else points[-1]
        seen = quoted == old and quoted_spaces[i] == old_spaces[i]
        if broken or not seen or "\n" in new_spaces[j]:
            new_spaces[j] = old_spaces[i]
    return "".join(space + word for space, word in zip(new_spaces, new + [""]))


def fitted(suggestion: Suggestion, found: str) -> Suggestion:
    """`suggestion` as if the model had quoted `found`, the text it was anchored to."""
    replacement = keep_spaces(found, suggestion.original, suggestion.replacement)
    if (found, replacement) == (suggestion.original, suggestion.replacement):
        return suggestion
    return suggestion.model_copy(update={"original": found, "replacement": replacement})
