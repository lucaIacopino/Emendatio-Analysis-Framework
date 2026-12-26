"""The current text: corrections in place, positions and line numbers (D-73). Run: pytest"""

import random

from core.anchor import Anchor
from core.chunking import chunk_document
from core.current import CurrentText
from core.document import Document, DocumentError
from llm.schema import AnalysisResult, Suggestion


def make(source, *changes):
    """One suggestion per (original, replacement), each at its first occurrence."""
    document = Document(source, chunk_document(source, 1, 500))
    for item in document.chunks:
        chunk, found, anchors = item.chunk, [], []
        for original, replacement in changes:
            start = chunk.text.find(original)
            if start >= 0:
                found.append(Suggestion(original=original, replacement=replacement,
                                        category="grammar", severity="error",
                                        explanation="test"))
                anchors.append(Anchor(found[-1], "exact", start, start + len(original)))
        document.set_analysis(chunk.id, AnalysisResult(has_errors=bool(found),
                                                       suggestions=found), anchors, "")
    return document


def ids(document):
    """original -> suggestion id"""
    return {s.suggestion.original: s.id for s in document.suggestions.values()}


def words(current):
    """sid -> the words of the current text it marks"""
    return {m.sid: current.text[m.start:m.end] for m in current.marks}


def test_without_decisions_it_is_the_reference_text():
    document = make("One two\nthree.\n", ("two", "2"))
    current = CurrentText(document)
    assert current.text == document.source
    assert current.numbers == [1, 2]
    assert words(current) == {0: "two"}


def test_changes_are_in_place_and_the_others_move():
    document = make("The results shows that the the method works.\n",
                    ("shows", "clearly show"), ("the the", "the"), ("works", "work"))
    sid = ids(document)
    document.accept(sid["shows"])
    document.accept(sid["the the"])
    current = CurrentText(document)
    assert current.text == "The results clearly show that the method works.\n"
    assert words(current) == {sid["shows"]: "clearly show", sid["the the"]: "",
                              sid["works"]: "works"}
    assert [m.state for m in current.marks] == ["accepted", "accepted", "pending"]


def test_a_blocked_suggestion_marks_the_words_that_took_its_place():
    document = make("The results shows that it works.\n",
                    ("shows", "show"), ("shows that", "indicates that"))
    sid = ids(document)
    document.accept(sid["shows"])
    assert words(CurrentText(document))[sid["shows that"]] == "show"


def test_numbers_are_those_of_the_reference_text():
    document = make("one\ntwo\nthree\nfour\n", ("two", "2a\n2b\n2c"), ("three\nfour", "3 four"))
    sid = ids(document)
    document.accept(sid["two"])
    current = CurrentText(document)
    assert current.text == "one\n2a\n2b\n2c\nthree\nfour\n"
    assert current.numbers == [1, 2, None, None, 3, 4]      # added lines have no number
    document.accept(sid["three\nfour"])
    current = CurrentText(document)
    assert current.text == "one\n2a\n2b\n2c\n3\nfour\n"      # the line break stays (D-97)
    assert current.numbers == [1, 2, None, None, 3, 4]


def test_a_line_added_before_another_does_not_take_its_number():
    document = make("one\ntwo\n", ("one\n", "one\nnew\n"))
    document.accept(0)
    current = CurrentText(document)
    assert current.text == "one\nnew\ntwo\n"
    assert current.numbers == [1, None, 2]
    document = make("one\ntwo\n", ("one\ntwo", "one\nnew two"))
    document.accept(0)
    assert CurrentText(document).numbers == [1, 2]          # a word added to the line


def test_a_number_after_a_removed_line():
    document = make("one\ntwo\nthree\n", ("one\ntwo\nthree", "one\nthree"))
    document.accept(0)
    current = CurrentText(document)
    assert current.text == "one\nthree\n"
    assert current.numbers == [1, 3]


def test_position_and_back():
    document = make("aa bb cc dd\n", ("bb", "longer words"))
    document.accept(0)
    current = CurrentText(document)
    assert current.position(0) == 0
    assert current.text[current.position(6):].startswith("cc")
    assert current.to_reference(current.position(6)) == 6
    assert current.position(4) == 3                         # inside the replaced words
    assert current.to_reference(7) == 3                     # inside the inserted words


def test_random_documents_against_the_document_model():
    """Same text and same spans as Document, for many random sets of decisions."""
    rng = random.Random(7)
    vocabulary = ["alpha", "beta", "gamma", "delta", "x\ny", "the"]
    for _ in range(200):
        source = "\n\n".join(" ".join(rng.choice(vocabulary) for _ in range(12))
                             for _ in range(3)) + "\n"
        document = Document(source, chunk_document(source, 1, 500))
        for item in document.chunks:
            text, found, anchors = item.chunk.text, [], []
            for _ in range(5):
                start = rng.randrange(len(text) - 6)
                end = start + rng.randint(1, 12)
                original = text[start:end]
                found.append(Suggestion(original=original, category="grammar",
                                        severity="error", explanation="t",
                                        replacement=rng.choice([original.upper(), "", "n\nm",
                                                                original + " more"])))
                anchors.append(Anchor(found[-1], "exact", start, start + len(original)))
            document.set_analysis(item.chunk.id, AnalysisResult(has_errors=True,
                                                                suggestions=found), anchors, "")
        for sid in document.suggestions:
            try:
                rng.choice([document.accept, document.accept, document.reject])(sid)
            except DocumentError:
                pass                                        # blocked: stays pending
        current = CurrentText(document)
        assert current.text == document.corrected_text()
        assert len(current.numbers) == current.lines.count
        numbers = [n for n in current.numbers if n is not None]
        assert numbers == sorted(set(numbers))
        for mark in current.marks:
            if mark.state == "accepted":
                assert current.text[mark.start:mark.end] == document.edit_of(mark.sid).text
            elif not document._conflicts(document.suggestions[mark.sid]):
                edit = document.edit_of(mark.sid)
                assert current.text[mark.start:mark.end] == source[edit.start:edit.end]
