"""Unit tests for core/document.py (no model needed). Run: pytest"""

import pytest

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import (Document, DocumentError, Edit, corrected_path,
                           effective_edit, save_corrected)
from llm.schema import AnalysisResult, Suggestion

P1 = "The results shows that the the proposed method is more faster."
P2 = "Our experiments was repeated twice on every dataset we had available."
P3 = "A final paragraph that is long enough to stand alone as its own chunk."
SOURCE = f"{P1}\n\n{P2}\n\n{P3}\n"


def sug(original: str, replacement: str) -> Suggestion:
    return Suggestion(original=original, replacement=replacement,
                      category="grammar", severity="error", explanation="test")


def make_document() -> Document:
    """Three one-paragraph chunks (min 1 word: no merging)."""
    return Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))


def analyze(doc: Document, chunk_id: int, suggestions: list[Suggestion]) -> list[int]:
    """Store a fake analysis for a chunk; return the new suggestion ids."""
    text = doc.chunks[chunk_id].chunk.text
    anchors = anchor_suggestions(text, suggestions)
    doc.set_analysis(chunk_id, AnalysisResult(has_errors=bool(suggestions),
                                              suggestions=suggestions),
                     anchors, doc.context_for(chunk_id))
    return doc.chunks[chunk_id].suggestion_ids


# --- effective edit (Luca's idea) -------------------------------------------
@pytest.mark.parametrize("original, replacement, word, new, longer", [
    (r"program.\footnote{This", r"program.\footnote{These", "This", "These",
     r"program.\footnote{This"),
    (r"\emph{immediatly}", r"\emph{immediately}", "immediatly", "immediately",
     r"\emph{immediatly}"),
    (r"The Enviroment}\label{a}", r"The Environment}\label{a}", "Enviroment", "Environment",
     r"Enviroment}\label{a}"),
    (r"\caption{Avarage time}", r"\caption{Average time}", "Avarage", "Average",
     r"\caption{Avarage"),
    (r"\caption{time}", r"\caption{The time}", "", "The ", ""),
    (r"\footnote{was not used.}", r"\footnote{was used.}", "not ", "", "not "),
    (r"the resluts here", r"the results here", "resluts", "results", "resluts"),
])
def test_in_latex_a_word_ends_at_the_braces(original, replacement, word, new, longer):
    """D-98; in the other formats nothing changes."""
    text = f"One {original} two."
    for doc_format, expected in [("tex", word), ("md", longer), ("txt", longer)]:
        document = Document(text, chunk_document(text, 1, 200, doc_format), doc_format)
        found = [Suggestion(original=original, replacement=replacement, category="grammar",
                            severity="error", explanation="e")]
        document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                              anchor_suggestions(document.chunks[0].chunk.text, found), "")
        edit = document.edit_of(0)
        if longer:
            assert text[edit.start:edit.end] == expected
        if doc_format == "tex":
            assert edit.text == new
        document.accept(0)
        assert document.corrected_text() == text.replace(original, replacement)


def test_two_errors_that_touch_the_same_command_do_not_exclude_each_other():
    text = r"It is a progam.\footnote{Ths is a note.}"
    found = [Suggestion(original=o, replacement=r, category="spelling", severity="error",
                        explanation="e")
             for o, r in [(r"Ths is", "This is"), (r"progam.\footnote{Ths",
                                                      r"progam.\footnote{This"),
                          (r"\footnote{Ths is a note.}", r"\footnote{Ths is a remark.}")]]
    document = Document(text, chunk_document(text, 1, 200, "tex"), "tex")
    document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                          anchor_suggestions(text, found), "")
    document.accept(2)
    assert document.blocked_by(0) == document.blocked_by(1) == []
    document.accept(1)
    assert document.blocked_by(0) == [1]                    # the same word, twice
    assert document.corrected_text() == r"It is a progam.\footnote{This is a remark.}"


def test_in_latex_the_same_correction_quoted_without_its_command_is_the_same():
    text = r"We stop \emph{immediatly} here."
    document = Document(text, chunk_document(text, 1, 200, "tex"), "tex")
    for original in (r"\emph{immediatly}", "immediatly"):
        found = [sug(original, original.replace("immediatly", "immediately"))]
        document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                              anchor_suggestions(text, found), "")
        if original.startswith("\\"):
            document.accept(0)
    assert [(s.id, s.state) for s in document.suggestions.values()] == [(0, "accepted")]


def test_effective_edit_keeps_only_what_changes():
    # the repeated "the " is removed (the second one: same result as removing the first)
    assert effective_edit(0, "the the proposed", "the proposed") == Edit(4, 8, "")
    assert effective_edit(10, "proposed method is more faster",
                          "proposed method is faster") == Edit(29, 34, "")
    # whole words: "shows" -> "show", not just the final "s"
    assert effective_edit(0, "results shows", "results show") == Edit(8, 13, "show")
    assert effective_edit(0, "three dataset", "three datasets") == Edit(6, 13, "datasets")
    assert effective_edit(0, "a b", "a new b") == Edit(2, 2, "new ")      # insertion


def test_overlapping_spans_without_real_conflict_can_both_be_accepted():
    doc = make_document()
    s1, s2 = analyze(doc, 0, [sug("the the proposed", "the proposed"),
                              sug("proposed method is more faster",
                                  "proposed method is faster")])
    doc.accept(s1)
    assert doc.blocked_by(s2) == []
    doc.accept(s2)
    assert doc.chunk_text(0) == "The results shows that the proposed method is faster."


def test_real_conflict_blocks_the_second_suggestion():
    doc = make_document()
    s1, s2 = analyze(doc, 0, [sug("results shows", "results show"),
                              sug("shows that", "indicates that")])
    doc.accept(s1)
    assert doc.blocked_by(s2) == [s1]
    with pytest.raises(DocumentError):
        doc.accept(s2)
    doc.revert(s1)                     # undoing the first one frees the second
    assert doc.blocked_by(s2) == []
    doc.accept(s2)
    assert doc.chunk_text(0).startswith("The results indicates that")


# --- decisions, undo, revert -------------------------------------------------
def test_accept_reject_edit_and_corrected_text():
    doc = make_document()
    a, b, c = analyze(doc, 0, [sug("results shows", "results show"),
                               sug("the the", "the"),
                               sug("more faster", "faster")])
    doc.accept(a)
    doc.reject(b)
    doc.edit(c, "quicker")
    assert doc.chunk_text(0) == "The results show that the the proposed method is quicker."
    assert doc.chunks[0].state == "reviewed"
    assert doc.corrected_text().startswith("The results show that the the proposed")
    assert doc.source.startswith(P1)                          # original never modified


def test_undo_is_multi_level_and_revert_works_on_any_suggestion():
    doc = make_document()
    a, b = analyze(doc, 0, [sug("results shows", "results show"), sug("the the", "the")])
    doc.accept(a)
    doc.accept(b)
    doc.revert(a)                                             # an older decision
    assert doc.chunk_text(0) == "The results shows that the proposed method is more faster."
    assert doc.undo() == a                                    # undo the revert
    assert doc.suggestions[a].state == "accepted"
    assert doc.undo() == b
    assert doc.undo() == a
    assert doc.chunk_text(0) == P1
    assert doc.undo() is None


# --- chunk states, stale, context -----------------------------------------------
def test_chunk_states_and_context():
    doc = make_document()
    assert [c.state for c in doc.chunks] == ["pending"] * 3
    [s] = analyze(doc, 0, [sug("results shows", "results show")])
    assert doc.chunks[0].state == "has_suggestions"
    analyze(doc, 1, [])
    assert doc.chunks[1].state == "clean"
    assert doc.context_for(0) == ""
    assert doc.context_for(1) == P1
    doc.accept(s)
    assert doc.context_for(1).startswith("The results show that")   # accepted only


def test_stale_marks_only_the_next_analyzed_chunk():
    doc = make_document()
    [s] = analyze(doc, 0, [sug("results shows", "results show")])
    analyze(doc, 1, [])
    analyze(doc, 2, [])
    doc.reject(s)                                   # no text change -> nothing stale
    assert doc.stale_chunks() == []
    doc.revert(s)
    doc.accept(s)                                   # text of chunk 0 changes
    assert doc.stale_chunks() == [1]                # chunk 2 is not touched
    analyze(doc, 1, [])                             # re-analysis clears it
    assert doc.stale_chunks() == []


def test_result_based_on_an_old_context_stays_stale():
    """The user decided in chunk 0 while chunk 1 was being analyzed (D-49)."""
    doc = make_document()
    [s] = analyze(doc, 0, [sug("results shows", "results show")])
    context_at_start = doc.context_for(1)           # the worker reads it, then calls the model
    doc.accept(s)                                   # ...meanwhile the user accepts in chunk 0
    doc.set_analysis(1, AnalysisResult(has_errors=False, suggestions=[]), [],
                     context_at_start)
    assert doc.stale_chunks() == [1]                # still to re-analyze
    analyze(doc, 1, [])                             # with the current context
    assert doc.stale_chunks() == []


def test_pending_next_chunk_does_not_become_stale():
    doc = make_document()
    [s] = analyze(doc, 0, [sug("results shows", "results show")])
    doc.accept(s)                                   # chunk 1 not analyzed yet
    assert doc.stale_chunks() == []


def test_code_chunks_are_skipped_and_ignored_for_context():
    source = f"{P1}\n\n```\ncode\n```\n\n{P2}\n"
    doc = Document(source, chunk_document(source, min_words=1, max_words=200))
    assert [c.state for c in doc.chunks] == ["pending", "skipped", "pending"]
    assert doc.context_for(2) == P1


def test_unanchored_suggestions_are_kept_but_not_applicable():
    doc = make_document()
    [s] = analyze(doc, 0, [sug("text that is not there at all", "x")])
    assert doc.suggestions[s].state == "unanchored"
    assert doc.chunks[0].state == "clean"
    with pytest.raises(DocumentError):
        doc.accept(s)
    assert doc.summary()["suggestions_unanchored"] == 1


# --- re-analysis keeps the decisions (D-38) ------------------------------------
def test_reanalysis_keeps_decisions_of_identical_suggestions():
    doc = make_document()
    a, b, c = analyze(doc, 1, [sug("experiments was", "experiments were"),
                               sug("twice", "two times"),
                               sug("every dataset", "each dataset")])
    analyze(doc, 2, [])
    doc.accept(a)
    doc.reject(b)
    doc.edit(c, "all datasets")
    analyze(doc, 2, [])                             # clear the stale flag these decisions set
    text = doc.chunk_text(1)
    # same three suggestions + a new one
    analyze(doc, 1, [sug("experiments was", "experiments were"),
                     sug("twice", "two times"),
                     sug("every dataset", "each dataset"),
                     sug("we had", "we have")])
    states = [doc.suggestions[i].state for i in doc.chunks[1].suggestion_ids]
    assert states == ["accepted", "rejected", "edited", "pending"]
    assert doc.chunk_text(1) == text                # nothing changed in the text...
    assert doc.stale_chunks() == []                 # ...so the next chunk is not stale


def test_reanalysis_recognises_the_same_change_with_another_quote():
    """P2 = "Our experiments was repeated twice on every dataset we had available." """
    doc = make_document()
    a, b, c = analyze(doc, 1, [sug("experiments was", "experiments were"),
                               sug("every dataset", "every datasets"), sug("we had", "we have")])
    doc.accept(a)
    doc.edit(b, "all datasets")
    doc.revert(b)
    text = doc.chunk_text(1)
    ids = analyze(doc, 1, [sug("Our experiments was repeated", "Our experiments were repeated"),
                           sug("dataset", "datasets"), sug("we had", "we did")])
    assert ids[:2] == [a, b] and ids[2] != c                    # another change: a new one
    assert [doc.suggestions[i].state for i in ids] == ["accepted", "pending", "pending"]
    assert doc.chunk_text(1) == text
    assert doc.undo() == b                                      # the text written by the user
    assert "twice on all datasets we had" in doc.chunk_text(1)  # still replaces its own quote
    assert doc.undo() == b and doc.undo() == a
    assert doc.chunk_text(1) == P2


def test_reanalysis_with_the_same_change_twice():
    """One applied, its copy ignored: neither decision may take the place of the other."""
    doc = make_document()
    a, b = analyze(doc, 1, [sug("was", "were"), sug("experiments was", "experiments were")])
    doc.reject(a)
    doc.accept(b)
    ids = analyze(doc, 1, [sug("was", "were"), sug("experiments was", "experiments were")])
    assert sorted(doc.suggestions[i].state for i in ids) == ["accepted", "rejected"]
    assert "experiments were" in doc.chunk_text(1)
    [left] = analyze(doc, 1, [sug("was", "were")])      # proposed once: the applied one stays
    assert doc.suggestions[left].state == "accepted"


def test_undo_skips_a_suggestion_that_no_longer_exists():
    doc = make_document()
    [a] = analyze(doc, 0, [sug("results shows", "results show")])
    [b] = analyze(doc, 1, [sug("twice", "two times")])
    doc.accept(a)
    doc.accept(b)
    analyze(doc, 1, [])
    assert doc.can_undo and doc.undo() == a
    assert not doc.can_undo and doc.undo() is None


def test_reanalysis_reports_applied_suggestions_that_disappeared():
    doc = make_document()
    [a] = analyze(doc, 1, [sug("experiments was", "experiments were")])
    analyze(doc, 2, [])
    doc.accept(a)
    dropped = doc.set_analysis(1, AnalysisResult(has_errors=False, suggestions=[]),
                               [], doc.context_for(1))
    assert [s.original for s in dropped] == ["experiments was"]
    assert doc.chunk_text(1) == P2                  # the accepted change is gone
    assert doc.stale_chunks() == [2]                # so the next chunk is stale


def test_corrected_segments_mark_the_applied_changes():
    doc = make_document()
    a, b = analyze(doc, 0, [sug("results shows", "results show"), sug("the the", "the")])
    doc.accept(a)
    doc.accept(b)
    segments = doc.corrected_segments(0)
    assert "".join(text for text, _ in segments) == doc.chunk_text(0)
    assert [text for text, sid in segments if sid == a] == ["show"]
    assert doc.edit_of(a).start == SOURCE.index("shows")


def test_corrected_span_follows_the_shifts_of_earlier_changes():
    doc = make_document()
    a, b = analyze(doc, 0, [sug("results shows", "results show"), sug("more faster", "faster")])
    text_span = lambda sid: doc.chunk_text(0)[slice(*doc.corrected_span(sid))]
    assert text_span(b) == "more "                  # pending: the original words
    doc.accept(a)                                   # 'shows' -> 'show': one char shorter
    assert text_span(a) == "show"                   # applied: the new words
    assert text_span(b) == "more "                  # still found after the shift
    assert doc.can_undo


@pytest.mark.parametrize("insertion_first", [True, False])
def test_an_insertion_right_before_a_replaced_word(insertion_first):
    """Both can be accepted (they touch different characters), in any order."""
    pairs = [sug("dataset we", "single dataset we"), sug("dataset", "corpus")]
    doc = make_document()
    analyze(doc, 1, pairs if insertion_first else pairs[::-1])
    insertion = next(i for i in doc.suggestions
                     if doc.suggestions[i].suggestion.original == "dataset we")
    [word] = set(doc.suggestions) - {insertion}
    doc.accept(word)
    doc.accept(insertion)
    expected = "Our experiments was repeated twice on every single corpus we had available."
    assert doc.chunk_text(1) == expected
    assert expected in doc.corrected_text()
    assert "".join(text for text, _ in doc.corrected_segments(1)) == expected
    assert expected[slice(*doc.corrected_span(insertion))] == "single "
    assert expected[slice(*doc.corrected_span(word))] == "corpus"


# --- navigation, summary, saving -----------------------------------------------
def test_navigation_follows_the_text_order():
    doc = make_document()
    analyze(doc, 1, [sug("experiments was", "experiments were")])
    a, b = analyze(doc, 0, [sug("more faster", "faster"), sug("results shows", "results show")])
    first = doc.next_suggestion()
    assert first == b                                         # "results shows" comes first
    assert doc.next_suggestion(first) == a
    assert doc.previous_suggestion(a) == b
    doc.accept(b)
    assert doc.next_suggestion() == a                         # only pending ones by default


def test_navigation_from_a_position_of_the_text():
    """Without a current suggestion the search starts where the cursor is."""
    doc = make_document()
    a, b = analyze(doc, 0, [sug("results shows", "results show"), sug("more faster", "faster")])
    first, second = doc.edit_of(a).start, doc.edit_of(b).start
    assert doc.next_suggestion(None, position=first) == a       # one that starts right there
    assert doc.next_suggestion(None, position=first + 1) == b
    assert doc.next_suggestion(None, position=second + 1) is None
    assert doc.previous_suggestion(None, position=second) == a
    assert doc.previous_suggestion(None, position=first) is None
    assert doc.next_suggestion(a, position=0) == b              # the suggestion wins


def test_summary_counts():
    doc = make_document()
    s1, s2 = analyze(doc, 0, [sug("results shows", "results show"),
                              sug("shows that", "indicates that")])
    doc.accept(s1)
    summary = doc.summary()
    assert summary["suggestions_pending"] == 1
    assert summary["suggestions_blocked"] == 1
    assert summary["pending"] == 2                            # chunks 1 and 2


def test_save_writes_a_new_file_and_keeps_the_original(tmp_path):
    original = tmp_path / "thesis.md"
    original.write_text(SOURCE, encoding="utf-8")
    doc = make_document()
    [s] = analyze(doc, 0, [sug("results shows", "results show")])
    doc.accept(s)
    path = save_corrected(doc, original)
    assert path == corrected_path(original) == tmp_path / "thesis.corrected.md"
    assert original.read_text(encoding="utf-8") == SOURCE
    assert path.read_text(encoding="utf-8").startswith("The results show that")
