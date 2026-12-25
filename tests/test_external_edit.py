"""The text after an external editor (D-68, D-76, D-77), without the interface."""

import random

import pytest

from core.anchor import Anchor, anchor_suggestions
from core.chunking import chunk_document, code_spans
from core.document import Document, DocumentError
from core.external_edit import apply_external_edit, unchanged_lines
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


def edit(document, old, new):
    """Replace `old` with `new` in the text the editor receives."""
    text = document.corrected_text()
    assert text.count(old) == 1
    return apply_external_edit(document, text.replace(old, new), chunker)


# --- which lines are unchanged ------------------------------------------------------
def test_unchanged_lines():
    assert unchanged_lines(list("abcd"), list("abcd")) == [(0, 0, 4)]
    assert unchanged_lines(list("abcd"), list("abXd")) == [(0, 0, 2), (3, 3, 1)]
    assert unchanged_lines(list("abcd"), list("aNbcd")) == [(0, 0, 1), (1, 2, 3)]
    assert unchanged_lines(list("aa"), list("aaa")) == [(0, 0, 2)]
    assert unchanged_lines(list("ab"), list("xy")) == []


# --- the rule: touched lines lose their suggestions, the others keep them ---------------
def test_nothing_changed():
    document = make()
    assert apply_external_edit(document, document.corrected_text(), chunker) is None


def test_a_final_newline_added_by_the_editor_is_not_a_change():
    document = make(SOURCE.rstrip("\n"))
    assert apply_external_edit(document, SOURCE, chunker) is None
    result = apply_external_edit(document, SOURCE.replace("Title", "Heading"), chunker)
    assert result.document.corrected_text() == SOURCE.replace("Title", "Heading").rstrip("\n")


def test_a_changed_line_loses_its_suggestion_and_its_chunk_is_analyzed_again():
    document = make()
    result = edit(document, "The eror is three.", "The eror is here.")
    new = result.document
    assert originals(new) == ["results shows", "datas", "end are"]
    assert result.removed == [sid(document, "eror")]
    [changed] = result.changed
    assert new.chunks[changed].chunk.text == "The eror is here."
    assert new.chunks[changed].state == "pending"
    assert [c.state for c in new.chunks] == ["clean", "has_suggestions", "pending",
                                             "has_suggestions"]
    assert new.stale_chunks() == [3]                    # the text before it changed (D-13)
    assert new.source[result.first_change:].startswith("here.")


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


def test_other_lines_of_a_changed_chunk_keep_their_suggestions():
    """The chunk (two lines) must be analyzed again, but the first line was not touched."""
    document = make()
    result = edit(document, "The datas is two.", "The datas is 2.")
    new = result.document
    assert "results shows" in originals(new) and "datas" not in originals(new)
    [changed] = result.changed
    assert new.chunks[changed].stale and new.chunks[changed].edited
    new.accept(sid(new, "results shows"))
    assert "results show one.\nThe datas is 2." in new.corrected_text()
    assert new.chunks[changed].stale                    # deciding does not cancel the request


# --- corrections already applied ------------------------------------------------------------
def test_applied_corrections_stay_and_can_still_be_undone():
    document = make()
    document.accept(sid(document, "results shows"))
    document.edit(sid(document, "end are"), "ends are")
    result = edit(document, "The eror is three.", "Three.")
    new = result.document
    assert new.corrected_text() == document.corrected_text().replace("The eror is three.",
                                                                     "Three.")
    assert new.undo() == sid(new, "end are")            # decisions taken before the editor
    assert new.undo() == sid(new, "results shows")
    assert new.corrected_text() == SOURCE.replace("The eror is three.", "Three.")


def test_an_applied_correction_on_a_changed_line_becomes_plain_text():
    document = make()
    document.accept(sid(document, "results shows"))
    result = edit(document, "The results show one.", "The results show ONE.")
    new = result.document
    assert "results shows" not in originals(new)
    assert "The results show ONE." in new.source        # part of the reference text now
    assert new.undo() is None


def test_a_new_analysis_does_not_take_away_what_the_author_saw():
    """The model does not propose the correction again: without a rule it would vanish."""
    document = make()
    first = sid(document, "results shows")
    document.accept(first)
    result = edit(document, "The datas is two.", "The data are two.")
    new, [changed] = result.document, result.changed
    assert analyze(new, changed, {}) == []              # no "correction lost" either
    assert new.corrected_text().startswith("# Title\n\nThe results show one.\nThe data are two.")
    assert not new.chunks[changed].stale and not new.chunks[changed].edited
    assert new.undo() == first                          # and it is still a decision


def test_a_new_analysis_that_proposes_it_again_keeps_the_decision():
    document = make()
    document.accept(sid(document, "results shows"))
    result = edit(document, "The datas is two.", "The datas is 2.")
    new, [changed] = result.document, result.changed
    analyze(new, changed)
    assert [new.suggestions[i].state for i in new.chunks[changed].suggestion_ids] == \
        ["accepted", "pending"]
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
            # 3. every suggestion still marks the words it was about
            for s in new.suggestions.values():
                old = document.suggestions[s.id]
                chunk = new.chunks[s.chunk_id]
                assert s.id in chunk.suggestion_ids and s.state == old.state
                assert chunk.chunk.text[s.anchor.start:s.anchor.end] == s.suggestion.original
            assert sorted(new.suggestions) == sorted(set(document.suggestions)
                                                     - set(result.removed))
            # 4. every chunk is analyzed, or asks to be
            for item in new.chunks:
                if item.chunk.id in result.changed:
                    assert item.state == "pending" or (item.stale and item.edited)
            # 5. undoing every decision gives back a text without corrections
            while new.undo() is not None:
                pass
            for s in list(new.suggestions):
                if new.suggestions[s].state not in ("pending", "unanchored"):
                    new.revert(s)
            assert new.corrected_text() == new.source
            decide(rng, new)
            document = new
