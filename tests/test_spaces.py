"""D-97: the line breaks and the spaces of the file are kept when a correction is applied."""

import json
import random

import pytest

from core.anchor import Anchor, anchor_suggestions
from core.chunking import chunk_document
from core.current import CurrentText
from core.document import Document
from core.markup import protect_markup
from core.spaces import find_words, fitted, keep_spaces, on_one_line
from evaluation.gold import load_gold
from evaluation.metrics import evaluate
from llm.config import load_config
from llm.schema import AnalysisResult, Suggestion

GOLD = load_gold("samples/report_sample.gold.toml")


def sug(original, replacement):
    return Suggestion(original=original, replacement=replacement, category="grammar",
                      severity="error", explanation="e")


def corrected(text, original, replacement, doc_format="tex", **expected):
    """The text after accepting one suggestion, as in the application."""
    document = Document(text, chunk_document(text, 1, 500, doc_format))
    [chunk] = [c.chunk for c in document.chunks]
    found = [sug(original, replacement)]
    anchors = anchor_suggestions(chunk.text, found)
    protect_markup(chunk.text, anchors, doc_format)
    assert anchors[0].discarded is None
    assert not expected or anchors[0].outcome == expected["outcome"]
    document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found), anchors, "")
    document.accept(0)
    return document.corrected_text()


# --- one replacement ------------------------------------------------------------------------
@pytest.mark.parametrize("found, quote, replacement, result", [
    # the three of the first run on LaTeX (session 18)
    ("we did not\nmeasured the", "we did not measured the", "we did not measure the",
     "we did not\nmeasure the"),
    ("does the cache need.\nHow", "does the cache need. How", "does the cache need? How",
     "does the cache need?\nHow"),
    ("A\nhigher hit rate therefore increases the load",
     "A higher hit rate therefore increases the load",
     "A higher hit rate therefore decreases the load",
     "A\nhigher hit rate therefore decreases the load"),
    # indentation, and a quote that already had the line break
    ("because\n        it are", "because it are", "because it is", "because\n        it is"),
    ("did not\nmeasured", "did not\nmeasured", "did not measure", "did not\nmeasure"),
    # a blank line between two paragraphs
    ("end\n\nStart", "end Start", "end. Start", "end.\n\nStart"),
    # words taken away: the break goes to the next word that stays
    ("of the\nthe requests", "of the the requests", "of the requests", "of the\nrequests"),
    ("of the the\nrequests", "of the the requests", "of the requests", "of the\nrequests"),
    ("suggest to\nstart with", "suggest to start with", "suggest starting with",
     "suggest starting\nwith"),
    ("a rate\n, the", "a rate , the", "a rate, the", "a rate,\nthe"),
    # ... or, if they were the last ones, before the last that stays
    ("of the\nthe", "of the the", "of the", "of\nthe"),
    ("to\nstart", "to start", "starting", "\nstarting"),
    ("one two\nthree", "one two three", "", "\n"),
    # words added: they stay on the line before
    ("For example\nthe page", "For example the page", "For example, all the page",
     "For example, all\nthe page"),
    ("in\ncase", "in case", "in the worst case", "in the worst\ncase"),
    # more words than before, or fewer, with a break in the middle
    ("x a\nb y", "x a b y", "x c d e y", "x c d\ne y"),
    ("x a b\nc y", "x a b c y", "x d e y", "x d e\ny"),
    # the replacement has the break too, in another place: one, not two
    ("one\ntwo", "one\ntwo", "one\nnew two", "one\nnew two"),
    ("one\n  two", "one\ntwo", "one\nnew two", "one\n  new two"),
    ("x a\nb y", "x a\nb y", "x c\nd e y", "x c\nd e y"),
    ("one\ntwo", "one\ntwo", "one\nnew\ntwo", "one\nnew\ntwo"),
    ("one\n  two", "one\ntwo", "one\nnew\ntwo", "one\nnew\n  two"),
    ("a b\nc", "a b\nc", "x\ny c", "x y\nc"),
    ("one\n", "one\n", "one\nnew\n", "one\nnew\n"),
    ("one\n", "one\n", "one\nnew", "one\nnew"),
    # spaces that are the error, on one line
    ("the  cache", "the  cache", "the cache", "the cache"),
    ("rate , the", "rate , the", "rate, the", "rate, the"),
    ("the cache", "the cache", "the  cache", "the  cache"),
    ("of the\nthe  cache", "of the the  cache", "of the the cache", "of the\nthe cache"),
    # ... and spaces that the model has only quoted badly
    ("the  cache are", "the cache are", "the cache is", "the  cache is"),
    ("The  Results are", "the  results are", "the results is", "the  results is"),
    ("one  two three", "one two three", "one three", "one three"),
    ("measured\n", "measured ", "measure ", "measure\n"),
    # a line break that is not in the file
    ("two words", "two words", "two\nwords", "two words"),
    # and one between added words, where the file has nothing
    ("two", "two", "2a\n2b", "2a\n2b"),
])
def test_the_space_of_the_file_is_kept(found, quote, replacement, result):
    assert keep_spaces(found, quote, replacement) == result


def test_on_one_line_nothing_changes():
    """All the runs on long_sample.md: every paragraph is a line."""
    rng, parts = random.Random(8), ["one", "two", ",", "the", " ", "  ", " ", " "]
    for _ in range(5000):
        quote, new = ("".join(rng.choice(parts) for _ in range(rng.randrange(1, 12)))
                      for _ in range(2))
        assert keep_spaces(quote, quote, new) == new
        s = sug(quote, new)
        assert fitted(s, quote) is s


def test_words_are_the_ones_of_the_correction_and_lines_stay():
    """Any wrapping of the text: the words are those proposed, and a break is lost only if
    there are not enough words left to put it between."""
    rng = random.Random(9)
    for _ in range(5000):
        old = [rng.choice("abcd") for _ in range(rng.randrange(1, 9))]
        new = [rng.choice("abcdx") for _ in range(rng.randrange(0, 9))]
        found = old[0] + "".join(rng.choice([" ", " ", "\n", "\n  "]) + w for w in old[1:])
        result = keep_spaces(found, " ".join(old), " ".join(new))
        assert result.split() == new
        assert result.count("\n") <= found.count("\n")
        assert ("\n" in result) == ("\n" in found)
        if new == old:
            assert result == found


def test_find_words():
    text = "a b\n  c a  b c. ab c"
    assert [text[s:e] for s, e in find_words(text, "a b c")] == ["a b\n  c", "a  b c"]
    assert find_words(text, "a.b") == find_words(text, " ") == []
    assert find_words("a a\na", "a a") == [(0, 3), (2, 5)]


def test_on_one_line():
    assert on_one_line("did not \n   measured  it") == "did not measured  it"


# --- in the text of a document --------------------------------------------------------------
def test_a_quote_on_one_line_is_found_in_a_wrapped_text():
    text = "One. We did not\nmeasured it.\nWe did not\n  measured it."
    anchors = anchor_suggestions(text, [sug("did not measured", "did not measure")] * 3)
    assert [a.outcome for a in anchors] == ["spacing"] * 3
    assert [text[a.start:a.end] for a in anchors] == [
        "did not\nmeasured", "did not\n  measured", "did not\nmeasured"]       # like D-17
    [a] = anchor_suggestions("not that; not\nthat", [sug("not that", "x")])
    assert (a.outcome, a.start) == ("exact", 0)                               # exact first


def test_an_indented_line_does_not_leave_letters_behind():
    """Before: "...every night.y night.": the span found was shorter than the text."""
    text = "excluded, because\n        it is probabely a program that runs every night."
    assert corrected(text, " ".join(text.split()),
                     " ".join(text.split()).replace("probabely", "probably"),
                     outcome="spacing") == text.replace("probabely", "probably")


def test_only_the_wrong_word_is_marked_and_the_lines_keep_their_number():
    text = "First line, we did not\nmeasured the energy\nused.\n"
    document = Document(text, chunk_document(text, 1, 500))
    found = [sug("did not measured the energy used", "did not measure the energy used")]
    document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                          anchor_suggestions(document.chunks[0].chunk.text, found), "")
    edit = document.edit_of(0)
    assert (text[edit.start:edit.end], edit.text) == ("measured", "measure")
    assert document.suggestion_lines(0) == (2, 2)
    document.accept(0)
    current = CurrentText(document)
    assert current.text == text.replace("measured", "measure")
    assert current.numbers == [1, 2, 3]


def test_a_correction_written_by_the_user_keeps_the_lines_too():
    """The dialog has one line: the user sees and writes a space."""
    text = "We did not\nmeasured it."
    document = Document(text, chunk_document(text, 1, 500))
    found = [sug("did not measured", "did not measure")]
    document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                          anchor_suggestions(text, found), "")
    document.edit(0, "never did measure")
    assert document.corrected_text() == "We never did\nmeasure it."


def test_the_same_suggestion_is_recognised_whatever_its_spaces():
    text = "We did not\nmeasured it."
    document = Document(text, chunk_document(text, 1, 500))
    for n, quote in enumerate(["did not measured", "did not\nmeasured", "not measured it"]):
        found = [sug(quote, quote.replace("measured", "measure"))]
        document.set_analysis(0, AnalysisResult(has_errors=True, suggestions=found),
                              anchor_suggestions(text, found), "")
        if n == 0:
            document.accept(0)
        assert document.suggestions[0].state == "accepted"          # D-38


# --- the metrics of experiment 5 ------------------------------------------------------------
QUOTES = {      # error -> (quote of the model, replacement), as in session 18
    5: ("How much memory does the cache need. How much work",
        "How much memory does the cache need? How much work"),
    15: ("A higher hit rate therefore increases the load on the database",
         "A higher hit rate therefore decreases the load on the database"),
    18: ("we did not measured the energy", "we did not measure the energy"),
}


def record_of(error_id, outcome):
    """One line of a run log: `fuzzy`, as it was written before D-97, or `spacing`."""
    config = load_config("config/default.toml")
    config["document"].update(format="tex", language="English")
    original, replacement = QUOTES[error_id]
    error = next(e for e in GOLD.errors if e.id == error_id)
    [chunk] = [c for c in chunk_document(GOLD.text, 40, 200, "tex")
               if c.start <= error.start < c.end]
    [anchor] = anchor_suggestions(chunk.text, [sug(original, replacement)])
    assert anchor.outcome == "spacing" and "\n" in chunk.text[anchor.start:anchor.end]
    record = {"config": config, "provider": "ollama", "model": "m", "prompt_version": "v0.4",
              "input": {"context": "", "target": chunk.text},
              "result": {"has_errors": True,
                         "suggestions": [sug(original, replacement).model_dump()]},
              "anchors": [{"suggestion": 0, "outcome": outcome, "start": anchor.start,
                           "end": anchor.end, "score": 0.98}]}
    return json.loads(json.dumps(record))


@pytest.mark.parametrize("outcome", ["fuzzy", "spacing"])
@pytest.mark.parametrize("error_id", QUOTES)
def test_right_corrections_on_two_lines_are_right(error_id, outcome):
    """Run 2026-12-26_145639: #5, #15 and #18 were "detected but wrong"."""
    report = evaluate([record_of(error_id, outcome)], GOLD)
    [status] = [e["status"] for e in report.errors if e["id"] == error_id]
    assert status == "corrected" and report.gold["detected"] == 0
    assert report.suggestions["wrong"] == 0 and report.precision == 1.0


def test_a_wrong_correction_on_two_lines_is_still_wrong():
    record = record_of(18, "fuzzy")
    record["result"]["suggestions"][0]["replacement"] = "we did not measures the energy"
    report = evaluate([record], GOLD)
    assert report.gold["detected"] == 1 and report.suggestions["wrong"] == 1


def test_the_report_has_one_line_for_each_error():
    from evaluation.metrics import format_report
    text = format_report(evaluate([record_of(18, "fuzzy")], GOLD))
    [row] = [r for r in text.splitlines() if r.lstrip().startswith("#18")]
    assert "we did not measured the energy -> we did not measure the energy" in row


def test_a_really_inexact_quote_keeps_the_lines_too():
    text = "The Results\nshows that it works."
    found = [sug("the results shows that it", "the results show that it")]
    [anchor] = anchor_suggestions(text, found)
    assert isinstance(anchor, Anchor) and anchor.outcome == "fuzzy"
    assert corrected(text, found[0].original, found[0].replacement) == \
        "the results\nshow that it works."


def test_a_change_next_to_a_command_is_not_about_the_word_after_it():
    """D-98 in the metrics: "program." is not the word of error #10, "This"."""
    record = record_of(18, "fuzzy")
    [chunk] = [c for c in chunk_document(GOLD.text, 40, 200, "tex") if r"\footnote{This" in c.text]
    found = [sug(r"program.\footnote{This users", r"software.\footnote{This users"),
             sug(r"program.\footnote{This users", r"program.\footnote{Those users")]
    [a, b] = anchor_suggestions(chunk.text, found)
    record["input"]["target"] = chunk.text
    record["result"]["suggestions"] = [s.model_dump() for s in found]
    record["anchors"] = [{"suggestion": i, "outcome": x.outcome, "start": a.start, "end": a.end,
                          "score": 1.0} for i, x in enumerate((a, b))]
    report = evaluate([record], GOLD)
    assert (report.suggestions["over_correction"], report.suggestions["wrong"]) == (1, 1)


def test_every_error_of_the_latex_sample_quoted_on_one_line():
    """Each with the words around it, up to three lines of the file, as one line."""
    config = load_config("config/default.toml")
    config["document"].update(format="tex", language="English")
    records, wrapped = [], 0
    for chunk in chunk_document(GOLD.text, 40, 200, "tex"):
        found = []
        for error in GOLD.errors:
            if chunk.kind != "text" or not chunk.start <= error.start < chunk.end:
                continue
            start, end = error.start - chunk.start, error.end - chunk.start
            before, after = chunk.text[:start].split(" ")[-6:], chunk.text[end:].split(" ")[:6]
            quote = " ".join(before) + chunk.text[start:end] + " ".join(after)
            wrapped += "\n" in quote
            right = " ".join(before) + error.expected[0] + " ".join(after)
            found.append(sug(" ".join(quote.split()), " ".join(right.split())))
        if not found:
            continue
        anchors = anchor_suggestions(chunk.text, found)
        assert {a.outcome for a in anchors} <= {"exact", "spacing"}
        protect_markup(chunk.text, anchors, "tex")
        records.append({
            "config": config, "provider": "ollama", "model": "m", "prompt_version": "v0.4",
            "input": {"context": "", "target": chunk.text},
            "result": {"has_errors": True, "suggestions": [s.model_dump() for s in found]},
            "anchors": [{"suggestion": i, "outcome": a.outcome, "start": a.start, "end": a.end,
                         "score": a.score} for i, a in enumerate(anchors)]})
    assert wrapped >= 10
    report = evaluate(records, GOLD)
    assert (report.precision, report.recall) == (1.0, 1.0)
