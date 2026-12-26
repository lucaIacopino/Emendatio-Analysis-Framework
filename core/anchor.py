"""Anchoring: find where each suggestion applies inside the chunk (D-06, D-17).

The model returns only text fragments ("original"); the software must
find their position in the chunk to highlight, navigate and replace them,
and must not trust the model blindly. Anchoring is sequential: each
search starts after the previous match (the cursor), because the prompt
asks for suggestions in order of appearance (rule 7b).

Every suggestion gets an outcome, recorded for the anchoring-rate metric:
- "exact":        the original occurs exactly once in the chunk
- "sequential":   it occurs several times; the first one after the cursor is used
- "out_of_order": no occurrence after the cursor, but one before it
- "spacing":      no exact occurrence, but the same words with other white space
                  between them, e.g. a line break of the file quoted as a space (D-97)
- "fuzzy":        no such occurrence; a close-enough span was found
- "not_found":    nothing found: the suggestion cannot be shown
"""

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from core.spaces import find_words
from llm.schema import Suggestion

Outcome = Literal["exact", "sequential", "out_of_order", "spacing", "fuzzy",
                  "not_found"]


@dataclass
class Anchor:
    """A suggestion with its position in the chunk (start/end: Python slice)."""

    suggestion: Suggestion
    outcome: Outcome
    start: int | None = None     # None when not found
    end: int | None = None
    score: float = 1.0           # similarity for "fuzzy", 1.0 for exact matches
    discarded: str | None = None  # why it is not proposed (core/markup.py), or None


def find_all(text: str, fragment: str) -> list[int]:
    """Return the start index of every occurrence of fragment in text."""
    positions = []
    start = text.find(fragment)
    while start != -1:
        positions.append(start)
        start = text.find(fragment, start + 1)
    return positions


def fuzzy_find(text: str, fragment: str, threshold: float) -> tuple[int, float] | None:
    """Best window of len(fragment) whose similarity is >= threshold.

    Returns (start, score) or None. Used when the model did not copy the
    original exactly (wrong capitalization, spacing, a changed character).
    """
    size = len(fragment)
    best_start, best_score = None, 0.0
    for start in range(0, len(text) - size + 1):
        score = SequenceMatcher(None, text[start:start + size], fragment).ratio()
        if score > best_score:
            best_start, best_score = start, score
    if best_start is None or best_score < threshold:
        return None
    return best_start, best_score


def anchor_suggestions(chunk: str, suggestions: list[Suggestion],
                       fuzzy_threshold: float = 0.85) -> list[Anchor]:
    """Anchor every suggestion in the chunk, in order, with its outcome."""
    anchors = []
    cursor = 0
    for suggestion in suggestions:
        original = suggestion.original
        positions = find_all(chunk, original)
        after_cursor = [p for p in positions if p >= cursor]

        if len(positions) == 1:
            start, outcome, score = positions[0], "exact", 1.0
        elif after_cursor:
            start, outcome, score = after_cursor[0], "sequential", 1.0
        elif positions:
            start, outcome, score = positions[0], "out_of_order", 1.0
        elif spans := find_words(chunk, original):
            start, end = next((s for s in spans if s[0] >= cursor), spans[0])
            anchors.append(Anchor(suggestion, "spacing", start, end))
            cursor = max(cursor, end)
            continue
        else:
            match = fuzzy_find(chunk, original, fuzzy_threshold)
            if match is None:
                anchors.append(Anchor(suggestion, "not_found", score=0.0))
                continue
            (start, score), outcome = match, "fuzzy"

        end = start + len(original)
        anchors.append(Anchor(suggestion, outcome, start, end, score))
        cursor = max(cursor, end)    # never move the cursor backwards
    return anchors
