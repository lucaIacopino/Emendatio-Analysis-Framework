"""The text after an external editor (D-68, D-76, D-77, D-79), without the interface."""

import random
import re
import time

import pytest

from core.anchor import Anchor, anchor_suggestions
from core.chunking import chunk_document, code_spans
from core.document import Document, DocumentError
from core.external_edit import (ExternalEdit, _Unchanged, _unchanged_words, apply_external_edit,
                                own_words, undo_external_edit, unchanged_runs)
from llm.schema import AnalysisResult, Suggestion

SOURCE = """# Title

The results shows one.
The datas is two.

The eror is three.

The end are four.
"""
FIXES = {"results shows": "results show", "datas": "data", "eror": "error", "end are": "end is"}


def chunker(text):
    return chunk_document(text, 1, 200)


def analyze(document, chunk_id, fixes=FIXES):
    text = document.chunks[chunk_id].chunk.text
    found = [Suggestion(original=o, replacement=r, category="grammar", severity="error",
                        explanation="x") for o, r in fixes.items() if o in text]
    return document.set_analysis(chunk_id, AnalysisResult(has_errors=bool(found),
                                                          suggestions=found),
                                 anchor_suggestions(text, found), document.context_for(chunk_id))


def make(source=SOURCE, fixes=FIXES):
    document = Document(source, chunker(source))
    for i, item in enumerate(document.chunks):
        if item.chunk.kind == "text":
            analyze(document, i, fixes)
    return document


def sid(document, original):
    return next(s.id for s in document.suggestions.values() if s.suggestion.original == original)


def originals(document):
    return [s.suggestion.original for s in document.suggestions.values()]


def undo_decisions(document):
    """Undo everything after the last edit in the editor; the ids, in order."""
    undone = []
    while document.can_undo and not isinstance(document.next_undo, ExternalEdit):
        undone.append(document.undo())
    return undone


def edit(document, old, new):
    """Replace `old` with `new` in the text the editor receives."""
    text = document.corrected_text()
    assert text.count(old) == 1
    return apply_external_edit(document, text.replace(old, new), chunker)


# --- what is unchanged: lines, then words -------------------------------------------
def test_unchanged_runs():
    assert unchanged_runs(list("abcd"), list("abcd")) == [(0, 0, 4)]
    assert unchanged_runs(list("abcd"), list("abXd")) == [(0, 0, 2), (3, 3, 1)]
    assert unchanged_runs(list("abcd"), list("aNbcd")) == [(0, 0, 1), (1, 2, 3)]
    assert unchanged_runs(list("aa"), list("aaa")) == [(0, 0, 2)]
    assert unchanged_runs(list("ab"), list("xy")) == []


def words_kept(old, new):
    """The unchanged spans of `old`; each must be the same text in `new`."""
    spans = _unchanged_words(old, new)
    for start, end, new_start in spans:
        assert old[start:end] == new[new_start:new_start + end - start]
    return [old[start:end] for start, end, _ in spans if start < end]


def test_unchanged_words():
    assert words_kept("one two three", "one 2 three") == ["one ", " three"]
    assert words_kept("one two", "one, two") == ["one", " two"]             # a comma is apart
    assert words_kept("it's well done", "its well-known done") == [" done"]
    assert words_kept("results shows", "results\nshows") == ["results", "shows"]
    assert words_kept("a  b", "a b") == ["a ", "b"] or words_kept("a  b", "a b") == ["a", " b"]


def test_equal_words_in_a_sentence_written_again_are_coincidences():
    """"of" is in both, but the author did not leave it there."""
    old = "Despite of this, the models are often trained once more"
    new = "Nobody can say how many of these experiments will ever be repeated"
    assert words_kept(old, new) == []
    # ...while one changed word on each side is not a new sentence
    assert words_kept("the results shows clear signs", "the outcomes shows strong signs") == [
        "the ", " shows ", " signs"]


def test_a_new_paragraph_is_not_a_change_of_the_next_one():
    """The first word is alone between what was added above and the changes after it."""
    old, new = "Models need much power.", "A new paragraph here.\n\nModels use a lot of it."
    assert "Models " in words_kept(old, new)


def test_an_empty_line_does_not_pair_different_paragraphs():
    """Every paragraph is followed by an empty line: equal, but not a sign of anything."""
    old = "a1 a2 a3\na4 a5\na6\n\nb1 b2 b3 b4 b5 b6 b7\n\nc1 c2 c3 c4 c5 c6\n\nd1 d2\n"
    new = "New one.\n\na1 a2 a3\na4 a5\n\n\nb1 X Y b3 b4 b5 b6 b7\n\nc2 X Y c4 c5 c6\n\nd1 d2\n"
    kept = [old[start:end].strip() for start, end, _ in _Unchanged(old, new).spans]
    assert [text for text in kept if text] == [
        "a1 a2 a3\na4 a5", "b1", "b3 b4 b5 b6 b7", "c2", "c4 c5 c6\n\nd1 d2"]


# --- the example agreed with Luca (D-77) ------------------------------------------------
PARAGRAPH = ("In this chapter we presents the method. The datas was collected in two weeks. "
             "We discuss about the limits. The analysis shows clear evidence of the effect.")
EXAMPLE = "# Title\n\n" + "Intro line.\n\n" * 3 + PARAGRAPH + "\n\nThe eror comes later.\n"
S1, S2, S3, S4 = "we presents", "The datas", "discuss about the", "analysis shows clear evidence"
EXAMPLE_FIXES = {S1: "we present", S2: "The data", S3: "discuss the",
                 S4: "analysis show clear evidence", "eror": "error"}


def example():
    """One paragraph on one line (9): S1 accepted, S2 ignored, S3 and S4 to decide."""
    document = make(EXAMPLE, EXAMPLE_FIXES)
    ids = [sid(document, original) for original in (S1, S2, S3, S4)]
    document.accept(ids[0])
    document.reject(ids[1])
    assert {document.suggestion_lines(i) for i in ids} == {(9, 9)}
    return document, ids


def states(document, ids):
    return [document.suggestions[i].state if i in document.suggestions else None for i in ids]


def test_a_word_changed_elsewhere_in_the_line_keeps_every_decision():
    """The word is inside the quote of S4, but it is not the word that S4 changes."""
    document, ids = example()
    text = document.corrected_text().replace("# Title\n", "# Title\n\nA new paragraph.\n") \
        .replace("clear", "strong")
    result = apply_external_edit(document, text, chunker)
    new = result.document
    assert new.corrected_text() == text and result.removed == []
    assert states(new, ids) == ["accepted", "rejected", "pending", "pending"]
    assert [new.suggestion_lines(i) for i in ids] == [(11, 11)] * 4         # 9 -> 11
    assert new.suggestion_lines(sid(new, "eror")) == (13, 13)               # 11 -> 13
    for i in ids:                                       # each one still on its own word
        old, e = document.edit_of(i), new.edit_of(i)
        assert new.source[e.start:e.end] == document.source[old.start:old.end]
        assert e.text == old.text
    new.accept(ids[3])
    assert "The analysis show strong evidence" in new.corrected_text()
    assert undo_decisions(new) == [ids[3]]


def test_only_the_suggestion_whose_word_changed_is_removed():
    document, ids = example()
    result = edit(document, "analysis shows clear", "analysis gives clear")
    assert result.removed == [ids[3]]
    assert states(result.document, ids) == ["accepted", "rejected", "pending", None]


def test_the_changed_part_is_analyzed_again_with_the_decisions_kept():
    """The model quotes S4 with the new word: it is the same suggestion all the same."""
    document, ids = example()
    result = edit(document, "clear", "strong")
    new, [changed] = result.document, result.changed
    assert new.chunks[changed].edited
    found = {"presents": "present", S2: "The data", S3: "discuss the",
             "shows strong evidence of": "show strong evidence of", "two weeks": "2 weeks"}
    assert analyze(new, changed, found) == []
    assert states(new, ids) == ["accepted", "rejected", "pending", "pending"]    # same ids
    assert new.suggestions[sid(new, "two weeks")].state == "pending"             # a new one
    assert len(new.chunks[changed].suggestion_ids) == 5
    assert "we present the" in new.corrected_text() and "The datas was" in new.corrected_text()


# --- the rule: touched words lose their suggestions, the others keep them ---------------
def test_nothing_changed():
    document = make()
    assert apply_external_edit(document, document.corrected_text(), chunker) is None


def test_a_final_newline_added_by_the_editor_is_not_a_change():
    document = make(SOURCE.rstrip("\n"))
    assert apply_external_edit(document, SOURCE, chunker) is None
    result = apply_external_edit(document, SOURCE.replace("Title", "Heading"), chunker)
    assert result.document.corrected_text() == SOURCE.replace("Title", "Heading").rstrip("\n")


def test_a_changed_word_loses_its_suggestion_and_its_chunk_is_analyzed_again():
    document = make()
    result = edit(document, "The eror is three.", "The fault is three.")
    new = result.document
    assert originals(new) == ["results shows", "datas", "end are"]
    assert result.removed == [sid(document, "eror")]
    [changed] = result.changed
    assert new.chunks[changed].chunk.text == "The fault is three."
    assert new.chunks[changed].state == "pending"
    assert [c.state for c in new.chunks] == ["clean", "has_suggestions", "pending",
                                             "has_suggestions"]
    assert new.stale_chunks() == [3]                    # the text before it changed (D-13)
    assert new.source[result.first_change:].startswith("fault is")


def test_suggestions_of_the_other_lines_move_with_their_line():
    document = make()
    result = edit(document, "# Title\n", "# Title\n\nA new paragraph.\nOn two lines.\n")
    new = result.document
    assert originals(new) == originals(document) and result.removed == []
    assert new.suggestion_lines(sid(new, "eror")) == (9, 9)         # it was 6
    for s in new.suggestions.values():
        e = new.edit_of(s.id)
        old = document.edit_of(s.id)
        assert new.source[e.start:e.end] == document.source[old.start:old.end]
    assert [new.chunks[i].chunk.text for i in result.changed] == [
        "A new paragraph.\nOn two lines."]


def test_other_words_of_a_changed_chunk_keep_their_suggestions():
    """The chunk must be analyzed again, but only one of its words was touched."""
    document = make()
    result = edit(document, "The datas is two.", "The numbers is 2.")
    new = result.document
    assert "results shows" in originals(new) and "datas" not in originals(new)
    [changed] = result.changed
    assert new.chunks[changed].stale and new.chunks[changed].edited
    new.accept(sid(new, "results shows"))
    assert "results show one.\nThe numbers is 2." in new.corrected_text()
    assert new.chunks[changed].stale                    # deciding does not cancel the request


@pytest.mark.parametrize("text, stays", [
    ("We surely results.", False),          # something written where the word would go
    ("We results, and more.", True),        # the two words are still next to each other
    ("They results.", False),
])
def test_words_to_add_are_about_the_words_around_them(text, stays):
    document = make("We results.\n", {"We results.": "We show results."})
    result = apply_external_edit(document, text + "\n", chunker)
    assert (result.removed == []) == stays
    if stays:
        result.document.accept(0)
        assert result.document.corrected_text() == "We show results, and more.\n"


@pytest.mark.parametrize("text", ["It is the end.", "It is a the end."])
def test_a_repeated_word_already_solved_by_the_author(text):
    """One of the two copies is gone: deleting the other one would be an error."""
    document = make("It is the the end.\n", {"the the": "the"})
    assert apply_external_edit(document, text + "\n", chunker).removed == [0]


def test_a_repeated_word_when_the_first_copy_is_to_delete():
    document = make("It is the the end.\n", {"is the": "is"})
    words = document.source[slice(*own_words(document, document.suggestions[0]))]
    assert words.split() == ["the", "the"]
    assert edit(document, "the the", "the a").removed == [0]


def test_a_fuzzy_quote_must_stay_whole():
    """It replaces the whole quote, so all its words are its own."""
    document = make("Our Results shows one thing.\n", {})
    s = Suggestion(original="our results shows", replacement="our results show",
                   category="grammar", severity="error", explanation="x")
    document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=[s]),
                          [Anchor(s, "fuzzy", 0, 17, 0.9)], "")
    assert edit(document, "one", "a").removed == []
    assert edit(document, "Our", "The").removed == [0]


# --- corrections already applied ------------------------------------------------------------
def test_applied_corrections_stay_and_can_still_be_undone():
    document = make()
    document.accept(sid(document, "results shows"))
    document.edit(sid(document, "end are"), "ends are")
    result = edit(document, "The eror is three.", "Three.")
    new = result.document
    assert new.corrected_text() == document.corrected_text().replace("The eror is three.",
                                                                     "Three.")
    new.revert(sid(new, "end are"))                     # decisions taken before the editor
    new.revert(sid(new, "results shows"))
    assert new.corrected_text() == SOURCE.replace("The eror is three.", "Three.")


def test_an_edited_correction_with_a_shorter_quote_is_still_the_same():
    """Its quote loses the changed words, in the original and in both new texts."""
    document = make()
    s = sid(document, "results shows")
    document.edit(s, "results clearly show")
    result = edit(document, "The results clearly", "The outcomes clearly")
    new = result.document
    assert new.corrected_text().count("The outcomes clearly show one.") == 1
    assert new.suggestions[s].suggestion.original == "shows"
    new.revert(s)
    assert "The outcomes shows one." in new.corrected_text()
    new.accept(s)
    assert "The outcomes show one." in new.corrected_text()
    assert new.undo() == s and new.undo() == s          # and back to the text of the editor
    assert "The outcomes clearly show one." in new.corrected_text()


def test_an_edited_correction_that_changes_more_words_than_the_proposal():
    """The user also changed "results": both words are its own."""
    document = make("The results shows one.\n", {"results shows one": "results show one"})
    document.edit(0, "outcomes show one")
    new = edit(document, "one", "two").document
    assert new.corrected_text() == "The outcomes show two.\n"
    assert new.suggestions[0].suggestion.original == "results shows"
    new.revert(0)
    assert new.corrected_text() == "The results shows two.\n"


def test_an_applied_correction_whose_words_changed_becomes_plain_text():
    document = make()
    document.accept(sid(document, "results shows"))
    result = edit(document, "The results show one.", "The results showed one.")
    new = result.document
    assert "results shows" not in originals(new)
    assert "The results showed one." in new.source      # part of the reference text now
    assert undo_decisions(new) == []


def test_an_applied_deletion_next_to_a_changed_word_stays():
    """Nothing of it is in the text, but its place is still between the same words."""
    document = make("They are be given here.\n", {"are be given": "are given"})
    document.accept(0)
    new = edit(document, "given", "sold").document
    assert new.corrected_text() == "They are sold here.\n"
    new.revert(0)
    assert new.corrected_text() == "They are be sold here.\n"


def test_an_applied_deletion_where_the_author_wrote_something():
    """The place is at the end of one unchanged part and at the beginning of the next."""
    document = make("They are be given here.\n", {"are be given": "are given"})
    document.accept(0)
    new = edit(document, "are given", "are never given").document
    assert new.corrected_text() == "They are never given here.\n"
    assert new.source.count("be ") == 1


def test_a_new_analysis_does_not_take_away_what_the_author_saw():
    """The model does not propose the correction again: without a rule it would vanish."""
    document = make()
    first = sid(document, "results shows")
    document.accept(first)
    result = edit(document, "The datas is two.", "The numbers are two.")
    new, [changed] = result.document, result.changed
    assert analyze(new, changed, {}) == []              # no "correction lost" either
    assert new.corrected_text().startswith("# Title\n\nThe results show one.\nThe numbers are two.")
    assert not new.chunks[changed].stale and not new.chunks[changed].edited
    new.revert(first)                                   # and it is still a decision
    assert "The results shows one." in new.corrected_text()


def test_a_new_analysis_that_proposes_it_again_keeps_the_decision():
    document = make()
    document.accept(sid(document, "results shows"))
    result = edit(document, "The datas is two.", "The datas is 2.")
    new, [changed] = result.document, result.changed
    analyze(new, changed)
    assert [new.suggestions[i].state for i in new.chunks[changed].suggestion_ids] == \
        ["accepted", "pending"]
    assert new.chunks[changed].suggestion_ids[0] == sid(document, "results shows")
    analyze(new, changed, {})                           # and again, later
    assert "The results show one." in new.corrected_text()


def test_an_ignored_suggestion_can_disappear_with_a_new_analysis():
    """Only applied corrections are protected: nothing of an ignored one is in the text."""
    document = make()
    document.reject(sid(document, "results shows"))
    result = edit(document, "The datas is two.", "The datas is 2.")
    new, [changed] = result.document, result.changed
    assert new.suggestions[sid(new, "results shows")].state == "rejected"
    analyze(new, changed, {})
    assert "results shows" not in originals(new)


def test_a_correction_that_wrote_a_line_is_touched_by_a_change_of_that_line():
    document = make(fixes={"The eror": "The eror\nis here:"})
    document.accept(0)
    result = edit(document, "is here: is three.", "is there: is three.")
    assert result.removed == [0]
    assert "The eror\nis there: is three." in result.document.source


def test_two_deletions_next_to_each_other():
    """In the current text they are at the same position: their order must not be lost."""
    document = make(fixes={" is three": "", "The eror": ""})
    for s in document.suggestions:
        document.accept(s)
    new = edit(document, "The end are four.", "The end.").document
    assert "\n.\n" in new.corrected_text()
    new.revert(0)
    new.revert(1)
    assert "The eror is three." in new.corrected_text()


# --- chunks ------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["The eror is three.\nOne more line.",
                                  "One more line.\nThe eror is three."])
def test_a_line_next_to_a_paragraph_makes_it_a_different_one(text):
    """The paragraph is analyzed as a whole, although its old line was not touched."""
    result = edit(make(), "The eror is three.", text)
    [changed] = result.changed
    assert result.document.chunks[changed].chunk.text == text
    assert "eror" in originals(result.document)


def test_a_word_glued_to_a_chunk_changes_it():
    """Chunks of one long paragraph: the second begins right after a space."""
    source = "One two three. Four five six.\n"
    document = Document(source, chunk_document(source, 1, 3))
    small = lambda text: chunk_document(text, 1, 3)
    glued = apply_external_edit(document, "One two three.Four five six.\n", small)
    assert "".join(c.chunk.text for c in glued.document.chunks).count("Four") == 1
    assert 1 in glued.changed or len(glued.changed) == len(glued.document.chunks)
    between = apply_external_edit(document, "One two three. New. Four five six.\n", small)
    assert [between.document.chunks[i].chunk.text for i in between.changed] == ["New."]


def test_an_unchanged_chunk_keeps_its_analysis():
    document = make()
    document.chunks[3].state, document.chunks[3].error = "error", "timeout"
    new = edit(document, "The eror is three.", "x").document
    assert (new.chunks[3].state, new.chunks[3].error) == ("error", "timeout")
    document.chunks[3].state = "analyzing"              # its result will be thrown away
    assert edit(document, "The eror is three.", "x").document.chunks[3].state == "pending"


def test_a_code_block_opened_in_the_editor_hides_what_follows():
    document = make()
    result = edit(document, "The eror is three.", "```\nThe eror is three.")
    new = result.document
    assert [c.chunk.kind for c in new.chunks] == ["text", "text", "code"]
    assert originals(new) == ["results shows", "datas"]         # "end are" is code now
    assert result.changed == []
    back = apply_external_edit(new, SOURCE, chunker).document    # and closed again
    assert [c.chunk.kind for c in back.chunks] == ["text"] * 4


def test_everything_deleted_and_written_again():
    document = make()
    empty = apply_external_edit(document, "", chunker)
    assert (empty.document.chunks, empty.changed, empty.document.source) == ([], [], "")
    assert sorted(empty.removed) == sorted(document.suggestions)
    again = apply_external_edit(empty.document, SOURCE, chunker)
    assert len(again.changed) == 4 and again.first_change == 0


def test_unanchored_suggestions_stay_with_their_chunk():
    document = make(fixes={**FIXES, "results shows": "results show"})
    found = [Suggestion(original="not in the text at all", replacement="x", category="grammar",
                        severity="error", explanation="x")]
    document.set_analysis(3, AnalysisResult(has_errors=True, suggestions=found),
                          anchor_suggestions(document.chunks[3].chunk.text, found),
                          document.context_for(3))
    new = edit(document, "The eror is three.", "x").document
    assert new.summary()["suggestions_unanchored"] == 1
    assert new.summary()["suggestions_pending"] == 2


# --- many random edits ---------------------------------------------------------------------------
WORDS = ["alpha", "beta", "gamma", "delta", "the", "of"]


def random_document(rng):
    lines = []
    for _ in range(rng.randint(4, 14)):
        lines.append(rng.choice(["", "", "```", "# Head"]) if rng.random() < 0.4 else
                     " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 8))))
    source = "\n".join(lines) + rng.choice(["", "\n"])
    document = Document(source, chunk_document(source, 3, 12))
    for item in document.chunks:
        if item.chunk.kind == "code" or rng.random() < 0.15:
            continue
        text, found, anchors = item.chunk.text, [], []
        for _ in range(rng.randint(0, 4)):
            start = rng.randrange(len(text))
            end = min(start + rng.randint(1, 15), len(text))
            original = text[start:end]
            found.append(Suggestion(original=original, category="grammar", severity="error",
                                    explanation="x", replacement=rng.choice(
                                        ["", original.upper(), "p\nq", original + " more",
                                         "new " + original])))
            anchors.append(Anchor(found[-1], "exact", start, end))
        document.set_analysis(item.chunk.id, AnalysisResult(has_errors=bool(found),
                                                            suggestions=found), anchors,
                              document.context_for(item.chunk.id))
    decide(rng, document)
    return document


def decide(rng, document):
    for s in list(document.suggestions):
        action = rng.choice([document.accept, document.accept, document.reject, None])
        try:
            if action and document.suggestions[s].state == "pending":
                action(s)
        except DocumentError:
            pass


@pytest.mark.parametrize("seed", range(4))
def test_random_edits_keep_every_promise(seed):
    rng = random.Random(seed)
    for _ in range(400):
        document = random_document(rng)
        for _ in range(2):                              # two sessions in the editor
            before = document.corrected_text()
            lines = before.split("\n")
            changed = set()
            for _ in range(rng.randint(1, 3)):          # changed lines are all different
                i = rng.randrange(len(lines))
                changed.add(i)
                lines[i] = rng.choice([f"UNIQUE {rng.random()}", f"{lines[i]} {rng.random()}",
                                       f"{rng.random()}\n\n{rng.random()}", "```"])
            text = "\n".join(lines)
            result = apply_external_edit(document, text, lambda t: chunk_document(t, 3, 12))
            if result is None:
                assert text in (before, before + "\n")
                continue
            new = result.document
            # 1. the text of the editor, exactly
            assert new.corrected_text() == (text if before.endswith("\n") or
                                            not text.endswith("\n") else text[:-1])
            # 2. chunks: in order, only spaces outside, code where the code is
            position = 0
            for number, item in enumerate(new.chunks):
                c = item.chunk
                assert c.id == number and new.source[c.start:c.end] == c.text
                assert not new.source[position:c.start].strip()
                position = c.end
            assert not new.source[position:].strip()
            assert [(c.chunk.start, c.chunk.end) for c in new.chunks
                    if c.chunk.kind == "code"] == code_spans(new.source)
            # 3. every suggestion still marks its words, and changes them as before
            for s in new.suggestions.values():
                old = document.suggestions[s.id]
                chunk = new.chunks[s.chunk_id]
                assert s.id in chunk.suggestion_ids and s.state == old.state
                assert chunk.chunk.text[s.anchor.start:s.anchor.end] == s.suggestion.original
                a, b = document.edit_of(s.id), new.edit_of(s.id)
                assert (document.source[a.start:a.end], a.text) == \
                    (new.source[b.start:b.end], b.text)
            assert sorted(new.suggestions) == sorted(set(document.suggestions)
                                                     - set(result.removed))
            # 4. every chunk is analyzed, or asks to be; what is not cut again loses nothing
            for item in new.chunks:
                if item.chunk.id in result.changed:
                    assert item.state == "pending" or (item.stale and item.edited)
            for item, (*_, known) in zip(document.chunks, new.next_undo.chunks):
                if isinstance(known, int):
                    assert new.chunks[known].suggestion_ids == item.suggestion_ids
                    assert new.chunks[known].chunk.text == item.chunk.text
            # 5. without the corrections, the text is the reference text
            for s in list(new.suggestions):
                if new.suggestions[s].state not in ("pending", "unanchored"):
                    new.revert(s)
            assert new.corrected_text() == new.source
            decide(rng, new)
            document = new


def numbered_document(rng):
    """Words all different (w0, w1, ...), so there is no doubt about what was changed."""
    count = 0
    paragraphs = []
    for _ in range(rng.randint(2, 5)):
        size = rng.randint(3, 25)
        words = [f"w{count + k}" for k in range(size)]
        count += size
        paragraphs.append("".join(w + rng.choice([" "] * 6 + ["\n"]) for w in words).strip())
    source = "\n\n".join(paragraphs) + "\n"
    document = Document(source, chunk_document(source, 5, 20))
    for item in document.chunks:
        words = [m for m in re.finditer(r"\S+", item.chunk.text)]
        found, anchors, used = [], [], set()
        for k in rng.sample(range(len(words)), min(4, len(words))):
            if k in used:
                continue
            used.add(k)
            first, last = max(k - rng.randint(0, 2), 0), min(k + rng.randint(0, 2), len(words) - 1)
            start, end = words[first].start(), words[last].end()
            quote, w = item.chunk.text[start:end], words[k]
            found.append(Suggestion(
                original=quote, replacement=quote[:w.start() - start] + w.group().upper()
                + quote[w.end() - start:], category="spelling", severity="error",
                explanation="x"))
            anchors.append(Anchor(found[-1], "exact", start, end))
        document.set_analysis(item.chunk.id, AnalysisResult(has_errors=bool(found),
                                                            suggestions=found), anchors,
                              document.context_for(item.chunk.id))
    decide(rng, document)
    return document


@pytest.mark.parametrize("seed", range(4))
def test_exactly_the_touched_suggestions_are_removed(seed):
    """The answer is known without the code under test: which words were changed."""
    rng = random.Random(seed)
    removed = kept = 0
    for _ in range(200):
        document = numbered_document(rng)
        text = document.corrected_text()
        words = rng.sample(re.findall(r"\w+", text), rng.randint(1, 4))
        for number, word in enumerate(words):
            new_word = rng.choice([f"n{number}", f"n{number} m{number}", ""])
            text = re.sub(rf"\b{word}\b", new_word, text)
        if rng.random() < 0.5:                          # and lines above
            text = "New paragraph.\n\n" + text
        result = apply_external_edit(document, text, lambda t: chunk_document(t, 5, 20))
        touched = {word.lower() for word in words}
        expected = [s.id for s in document.suggestions.values()
                    if document.source[slice(*(lambda e: (e.start, e.end))(
                        document.edit_of(s.id)))] in touched]
        assert sorted(result.removed) == sorted(expected)
        removed, kept = removed + len(expected), kept + len(result.document.suggestions)
    assert removed > 100 and kept > 1000                # both cases really happen


def test_a_long_text_written_again_is_compared_quickly():
    """40 000 words, with the frequencies of a real text (a few words are everywhere)."""
    rng = random.Random(1)
    words = [f"w{n}" for n in range(3000)]
    weights = [1 / n for n in range(1, 3001)]
    text = lambda: " ".join(rng.choices(words, weights, k=40000)) + "\n"
    old, new = text(), text()
    start = time.perf_counter()
    _Unchanged(old, new)
    assert time.perf_counter() - start < 5


# --- undoing an edit (D-79) -------------------------------------------------------------------------
def snapshot(document):
    """Everything the user sees or can do, except what depends on the undo itself."""
    return (document.source, document.corrected_text(),
            [(c.chunk, c.state, c.stale, c.edited, c.error, c.context_used, c.suggestion_ids)
             for c in document.chunks],
            {i: (s.chunk_id, s.suggestion, s.anchor, s.state, s.edited_text, s.pinned)
             for i, s in document.suggestions.items()})


def test_undo_brings_back_text_lines_and_removed_suggestions():
    document, ids = example()
    before = snapshot(document)
    text = document.corrected_text().replace("# Title\n", "# Title\n\nA new paragraph.\n") \
        .replace("shows", "gives").replace("we present", "we introduce")
    new = apply_external_edit(document, text, chunker).document
    assert states(new, ids) == [None, "rejected", "pending", None]
    back = undo_external_edit(new)
    assert snapshot(back.document) == before
    assert states(back.document, ids) == ["accepted", "rejected", "pending", "pending"]
    assert back.document.suggestion_lines(ids[3]) == (9, 9)
    assert back.changed == [] and back.document.source[back.first_change:].startswith("Intro line")
    assert back.document.undo() == ids[1]               # then the decisions before the edit
    assert back.document.undo() == ids[0]
    assert not back.document.can_undo and back.document.corrected_text() == EXAMPLE


def test_the_undo_stack_keeps_only_the_difference():
    """A long text, one changed line: nothing else of the text is stored."""
    source = "\n\n".join(f"Paragraph number {n} with an eror." for n in range(500)) + "\n"
    document = make(source)
    new = edit(document, "number 250 with", "number 250, with").document
    entry = new.next_undo
    [hunk] = entry.hunks
    assert (hunk.line, hunk.before, hunk.after) == (
        500, ["Paragraph number 250 with an eror."], ["Paragraph number 250, with an eror."])
    kept = [known for *_, known in entry.chunks if not isinstance(known, int)]
    assert len(kept) == 1 and kept[0].item.chunk is None and len(kept[0].suggestions) == 1


def test_edits_are_undone_one_at_a_time():
    document, ids = example()
    snapshots = [snapshot(document)]
    for old, new in (("clear", "strong"), ("two weeks", "three weeks"), ("# Title", "# New")):
        document = edit(document, old, new).document
        snapshots.append(snapshot(document))
    document.accept(ids[2])                             # a decision after the last one
    with pytest.raises(DocumentError):
        undo_external_edit(document)                    # the decision comes first
    assert document.undo() == ids[2]
    with pytest.raises(DocumentError):
        document.undo()                                 # and now the edit
    for expected in reversed(snapshots[:-1]):
        document = undo_external_edit(document).document
        assert snapshot(document) == expected
    assert undo_decisions(document) == [ids[1], ids[0]] and not document.can_undo


def test_undo_after_the_new_analysis_of_the_changed_part():
    """What the model found meanwhile in the changed part goes away with it."""
    document, ids = example()
    before = snapshot(document)
    result = edit(document, "analysis shows clear", "analysis gives clear")
    new, [changed] = result.document, result.changed
    analyze(new, changed, {"presents": "present", "gives": "give"})     # S2, S3 not proposed
    assert states(new, ids) == ["accepted", None, None, None]
    new.accept(sid(new, "gives"))
    assert undo_decisions(new) == [sid(new, "gives")]
    back = undo_external_edit(new).document
    assert snapshot(back) == before
    assert undo_decisions(back) == [ids[1], ids[0]]     # their decisions can be undone again


def test_undo_keeps_what_happened_in_the_other_parts():
    """A chunk that did not change is not put back to how it was."""
    document = make()
    eror, last = sid(document, "eror"), len(document.chunks) - 1
    new = edit(document, "The datas is two.", "The numbers is two.").document
    new.accept(eror)
    analyze(new, 2)                                     # same answer: the decision stays
    new.set_error(last, "timeout")
    assert undo_decisions(new) == [eror]
    new.accept(eror)
    new._undo.pop()                                     # as if it could not be undone
    back = undo_external_edit(new).document
    assert back.suggestions[eror].state == "accepted"
    assert back.chunks[last].state == "error"
    assert "The datas is two." in back.source and "The error is three." in back.corrected_text()


def test_parts_never_analyzed_are_asked_for_again():
    document = Document(SOURCE, chunker(SOURCE))
    document.set_analyzing(1)
    new = edit(document, "The datas is two.", "x").document
    back = undo_external_edit(new)
    assert back.document.chunks[1].state == "pending" and back.changed == [1]


@pytest.mark.parametrize("seed", range(4))
def test_random_edits_are_undone_exactly(seed):
    rng = random.Random(seed)
    cut = lambda t: chunk_document(t, 3, 12)
    for _ in range(300):
        document = random_document(rng)
        snapshots = []
        for _ in range(rng.randint(1, 3)):
            text = document.corrected_text()
            words = text.split(" ")
            for _ in range(rng.randint(1, 3)):
                k = rng.randrange(len(words))
                words[k] = rng.choice(["", "new", words[k] + "\n\nmore", "```\n" + words[k],
                                       words[k] + ",", words[k][1:]])
            result = apply_external_edit(document, " ".join(words), cut)
            if result is None:
                continue
            snapshots.append(snapshot(document))
            document = result.document
            for i in result.changed:                    # the changed parts, analyzed again
                if rng.random() < 0.5:
                    analyze(document, i, {"alpha": "ALPHA", "the": "The"})
            decide(rng, document)
        for expected in reversed(snapshots):
            undo_decisions(document)
            document = undo_external_edit(document).document
            assert document.corrected_text() == expected[1]
            assert document.source == expected[0]
            assert snapshot(document)[3] == expected[3]
            assert [(c.chunk, c.state, c.stale) for c in document.chunks] == \
                [(chunk, state, stale) for chunk, state, stale, *_ in expected[2]]


# --- LaTeX: words that touch a command (D-98) ----------------------------------------------
def test_a_command_changed_around_a_word_leaves_its_correction():
    text = "We stop \\emph{immediatly} here."
    fixes = {"stop \\emph{immediatly} here": "stop \\emph{immediately} here"}
    document = Document(text, chunk_document(text, 1, 200, "tex"), "tex")
    analyze(document, 0, fixes)
    document.accept(0)
    result = edit(document, "\\emph", "\\textbf")
    assert result.removed == [] and result.document.suggestions[0].state == "accepted"
    assert result.document.corrected_text() == "We stop \\textbf{immediately} here."
    result.document.revert(0)
    assert result.document.corrected_text() == "We stop \\textbf{immediatly} here."


def test_a_quote_with_a_command_stays_whole_if_it_did_not_change():
    text = "We stop \\emph{immediatly} here, of course."
    document = Document(text, chunk_document(text, 1, 200, "tex"), "tex")
    quote = "stop \\emph{immediatly} here"
    analyze(document, 0, {quote: quote.replace("tly", "tely")})
    result = edit(document, "course", "necessity")
    assert originals(result.document) == [quote]
