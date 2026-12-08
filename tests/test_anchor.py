"""Unit tests for core/anchor.py. Run from the repository root: pytest"""

from core.anchor import anchor_suggestions, find_all
from llm.schema import Suggestion


def sug(original: str, replacement: str = "X") -> Suggestion:
    """Build a minimal suggestion for the tests."""
    return Suggestion(original=original, replacement=replacement,
                      category="grammar", severity="error", explanation="test")


def test_find_all_returns_every_occurrence():
    assert find_all("a b a b a", "a") == [0, 4, 8]
    assert find_all("abc", "z") == []


def test_exact_unique_match():
    chunk = "The results shows that it works."
    [a] = anchor_suggestions(chunk, [sug("results shows")])
    assert a.outcome == "exact"
    assert chunk[a.start:a.end] == "results shows"


def test_repeated_fragment_uses_first_after_cursor():
    chunk = "The model is fast. The model is cheap, the model is small."
    anchors = anchor_suggestions(chunk, [sug("fast"), sug("model is")])
    assert anchors[1].outcome == "sequential"
    # the first "model is" after "fast" is the second one in the chunk
    assert anchors[1].start == chunk.find("model is", chunk.find("fast"))


def test_out_of_order_is_still_found():
    chunk = "Alpha beta gamma delta."
    anchors = anchor_suggestions(chunk, [sug("delta"), sug("beta")])
    assert [a.outcome for a in anchors] == ["exact", "exact"]
    # a repeated fragment that appears only before the cursor
    chunk2 = "one two one three"
    anchors2 = anchor_suggestions(chunk2, [sug("three"), sug("one")])
    assert anchors2[1].outcome == "out_of_order"
    assert anchors2[1].start == 0


def test_fuzzy_match_on_wrong_capitalization():
    chunk = "the experiments was conducted on three dataset."
    [a] = anchor_suggestions(chunk, [sug("The experiments was")])
    assert a.outcome == "fuzzy"
    assert chunk[a.start:a.end] == "the experiments was"
    assert a.score >= 0.85


def test_not_found():
    chunk = "Nothing to see here."
    [a] = anchor_suggestions(chunk, [sug("completely different text")])
    assert a.outcome == "not_found"
    assert a.start is None and a.end is None


def test_real_model_answer_anchors_exactly():
    """The five originals returned by qwen3.5:9b on the prompt.md example."""
    chunk = ("The experiments was conducted on three dataset. The results shows that\n"
             "the the proposed method is more faster than the baseline.")
    originals = ["The experiments was conducted", "on three dataset",
                 "The results shows", "the the proposed method", "is more faster"]
    anchors = anchor_suggestions(chunk, [sug(o) for o in originals])
    assert [a.outcome for a in anchors] == ["exact"] * 5
    assert [chunk[a.start:a.end] for a in anchors] == originals
