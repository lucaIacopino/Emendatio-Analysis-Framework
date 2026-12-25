"""D-58: metrics of a run against the gold standard, one test per rule.

Run logs are written with the real RunLogger, so their format is the one of
real runs; the "model" is a dictionary of suggestions per chunk."""

from pathlib import Path
from tempfile import mkdtemp

import pytest

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from evaluation.gold import load_gold
from evaluation.metrics import evaluate, f_beta, format_report, gold_for_run, read_run
from evaluation.runlog import RunLogger
from llm.analyze import Analysis, AnalysisError
from llm.config import load_config
from llm.providers import select_provider
from llm.schema import AnalysisResult, LLMReply, Suggestion

GOLD = load_gold("samples/long_sample.gold.toml")
CHUNKS = [c for c in chunk_document(GOLD.text, 40, 200) if c.kind == "text"]


def error(n):
    return GOLD.errors[n - 1]


def chunk_of(n):
    return next(c for c in CHUNKS if c.start <= error(n).start < c.end)


def sug(original, replacement):
    return Suggestion(original=original, replacement=replacement, category="grammar",
                      severity="error", explanation="test")


def write_run(tmp_path, per_chunk=None, fail=(), extra_records=()):
    """per_chunk: {chunk id: [Suggestion]}; fail: chunk ids that fail; extra_records:
    (chunk id, [Suggestion]) logged after the others (a re-analysis)."""
    config = load_config("config/default.toml")
    select_provider(config)
    # A new folder per run: two runs started in the same second would otherwise
    # share the file name (timestamp to the second) and be appended together.
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    logger = RunLogger(config, label="long_sample", runs_dir=Path(mkdtemp(dir=tmp_path)))
    reply = LLMReply(content="{}", thinking=None,
                     metrics={"prompt_tokens": 100, "output_tokens": 20, "load_s": 0.0,
                              "total_s": 2.0})
    previous = ""
    plan = [(c, (per_chunk or {}).get(c.id, [])) for c in CHUNKS]
    plan += [(next(c for c in CHUNKS if c.id == cid), s) for cid, s in extra_records]
    for chunk, suggestions in plan:
        if chunk.id in fail:
            logger.log(previous, chunk.text, error=AnalysisError("no usable answer"))
        else:
            result = AnalysisResult(has_errors=bool(suggestions), suggestions=suggestions)
            logger.log(previous, chunk.text,
                       analysis=Analysis(result=result, attempts=1, replies=[reply]),
                       anchors=anchor_suggestions(chunk.text, suggestions))
        previous = chunk.text
    return read_run(logger.path)


def status(report, n):
    return report.errors[n - 1]["status"]


def test_nothing_found(tmp_path):
    report = evaluate(write_run(tmp_path), GOLD)
    assert report.gold["corrected"] == 0 and report.gold["missed"] == 17
    assert report.precision == 0 and report.recall == 0 and report.f05 == 0
    assert report.chunks == {"text": 12, "analyzed": 12, "failed": 0, "not_analyzed": 0}
    assert report.timing["total_s"] == 24.0 and report.timing["prompt_tokens"] == 1200


def test_correct_suggestion(tmp_path):
    report = evaluate(write_run(tmp_path, {chunk_of(1).id: [sug("has became", "has become")]}),
                      GOLD)
    assert status(report, 1) == "corrected"
    assert report.suggestions["correct"] == 1 and report.precision == 1.0
    assert report.recall == pytest.approx(1 / 17)


def test_either_the_of_a_repetition_is_correct(tmp_path):
    """#7 'removes the the weights': the gold deletes the second 'the', the model the first."""
    report = evaluate(write_run(tmp_path, {chunk_of(7).id: [sug("the the", "the")]}), GOLD)
    assert status(report, 7) == "corrected"


def test_any_accepted_alternative_is_correct(tmp_path):
    """#14 (semantic): 'decreases' is one of the accepted corrections."""
    report = evaluate(write_run(tmp_path, {chunk_of(14).id: [
        sug("therefore increases the", "therefore decreases the")]}), GOLD)
    assert status(report, 14) == "corrected"


def test_detected_but_wrong(tmp_path):
    report = evaluate(write_run(tmp_path, {chunk_of(9).id: [sug("can effect", "can effects")]}),
                      GOLD)
    assert status(report, 9) == "detected"
    assert report.suggestions["wrong"] == 1 and report.precision == 0.0


def test_over_correction(tmp_path):
    clean = next(c for c in CHUNKS if not any(c.start <= e.start < c.end for e in GOLD.errors))
    word = clean.text.split()[3]
    report = evaluate(write_run(tmp_path, {clean.id: [sug(word, word + "s")]}), GOLD)
    assert report.suggestions["over_correction"] == 1
    assert report.others[0]["kind"] == "over_correction"


EMPTY = "A typical configuration looks like this:"      # proposed as it is by the model (en_GB)


def chunk_with(words):
    return next(c for c in CHUNKS if words in c.text)


def test_a_suggestion_that_changes_nothing(tmp_path):
    """D-82: not an over-correction, but still in the denominator of the precision."""
    report = evaluate(write_run(tmp_path, {
        chunk_of(1).id: [sug("has became", "has become")],
        chunk_with(EMPTY).id: [sug(EMPTY, EMPTY)]}), GOLD)
    assert report.suggestions["no_change"] == 1 and report.suggestions["over_correction"] == 0
    assert report.suggestions["anchored"] == 2 and report.precision == 0.5
    assert [(o["kind"], o["original"]) for o in report.others] == [("no_change", EMPTY)]
    assert "0 over-corrections, 1 no change" in format_report(report)


def test_an_empty_suggestion_on_an_error_detects_nothing(tmp_path):
    """The words of the error proposed as they are: the error is missed, not detected."""
    report = evaluate(write_run(tmp_path, {chunk_of(9).id: [sug("can effect", "can effect")]}),
                      GOLD)
    assert status(report, 9) == "missed" and report.gold["detected"] == 0
    assert report.suggestions["no_change"] == 1 and report.suggestions["wrong"] == 0


def test_what_counts_is_the_text_and_not_the_quote(tmp_path):
    """A quote that is not exact (fuzzy anchor) takes the place of the words of the text."""
    lower = EMPTY.replace("A typical", "a typical")
    where = chunk_with(EMPTY).id
    report = evaluate(write_run(tmp_path, {where: [sug(lower, EMPTY)]}), GOLD)
    assert report.suggestions["no_change"] == 1             # "A" is already there
    report = evaluate(write_run(tmp_path, {where: [sug(lower, lower)]}), GOLD)
    assert report.suggestions["over_correction"] == 1       # it would write "a"


def test_an_empty_suggestion_that_is_not_in_the_chunk(tmp_path):
    """Not anchored: it stays leakage or unanchored, outside the precision."""
    second, quote = CHUNKS[1], CHUNKS[0].text.split(".")[0][:30]
    report = evaluate(write_run(tmp_path, {second.id: [
        sug(quote, quote), sug("words that appear nowhere at all",
                               "words that appear nowhere at all")]}), GOLD)
    assert report.suggestions["context_leakage"] == 1 and report.suggestions["unanchored"] == 1
    assert report.suggestions["no_change"] == 0


def recorded_run(tmp_path, missed=(), empty=False):
    """A run with the suggestions of the real ones (session 11): the errors of the
    gold except `missed`, the four known over-corrections, the empty suggestion."""
    text, plan = GOLD.text, {}
    for e in GOLD.errors:
        if e.id not in missed:
            start = max(text.rfind(s, 0, e.start - 1) for s in " \n") + 1
            end = min(text.find(s, e.end + 1) for s in " \n")
            plan.setdefault(chunk_of(e.id).id, []).append((start, sug(
                text[start:end], text[start:e.start] + e.expected[0] + text[e.end:end])))
    others = [("organised", "organized"), ("Mixed precision", "Mixed-precision"),
              ("improvement of the accuracy", "improvement in accuracy"),
              ("In the first epochs", "In the first epoch")]
    for original, replacement in others + ([(EMPTY, EMPTY)] if empty else []):
        plan.setdefault(chunk_with(original).id, []).append(
            (text.find(original), sug(original, replacement)))
    return evaluate(write_run(tmp_path, {
        chunk: [s for _, s in sorted(found, key=lambda f: f[0])]
        for chunk, found in plan.items()}), GOLD)


@pytest.mark.parametrize("missed, empty, kinds, numbers", [
    ((), False, (17, 0, 4, 0), ("0.810", "1.000", "0.842")),            # English
    ((17,), True, (16, 0, 4, 1), ("0.762", "0.941", "0.792")),          # British English
])
def test_the_numbers_already_recorded_do_not_change(tmp_path, missed, empty, kinds, numbers):
    """Precision, recall and F0.5 of the runs in the thesis log, before and after D-82."""
    report = recorded_run(tmp_path, missed, empty)
    s = report.suggestions
    assert (s["correct"], s["wrong"], s["over_correction"], s["no_change"]) == kinds
    assert tuple(f"{x:.3f}" for x in (report.precision, report.recall, report.f05)) == numbers


def test_context_leakage_and_unanchored(tmp_path):
    second = CHUNKS[1]
    from_previous = CHUNKS[0].text.split(".")[0][:30]            # a quote of the context
    report = evaluate(write_run(tmp_path, {second.id: [
        sug(from_previous, from_previous.upper()),
        sug("words that appear nowhere at all", "x")]}), GOLD)
    assert report.suggestions["context_leakage"] == 1
    assert report.suggestions["unanchored"] == 1
    assert report.suggestions["anchored"] == 0                   # not in precision


def test_errors_in_a_failed_chunk(tmp_path):
    failed = chunk_of(1)
    report = evaluate(write_run(tmp_path, fail={failed.id}), GOLD)
    assert status(report, 1) == "missed (chunk failed)"
    assert report.chunks["failed"] == 1 and report.gold["in_failed_chunks"] >= 1


def test_last_analysis_of_a_chunk_counts(tmp_path):
    """Re-analysis (Ctrl+R): the later record replaces the earlier one."""
    c = chunk_of(1)
    report = evaluate(write_run(tmp_path, {c.id: [sug("has became", "has becomes")]},
                                extra_records=[(c.id, [sug("has became", "has become")])]),
                      GOLD)
    assert status(report, 1) == "corrected" and report.suggestions["wrong"] == 0
    assert report.timing["chunks_reanalyzed"] == 1


def test_records_of_another_text_are_reported(tmp_path):
    records = write_run(tmp_path)
    records[0]["input"]["target"] = "A sentence that is not in the sample."
    report = evaluate(records, GOLD)
    assert report.warnings and report.chunks["not_analyzed"] == 1


def test_f05_and_gold_from_the_run_name():
    assert f_beta(1.0, 0.5) == pytest.approx(1.25 * 0.5 / (0.25 + 0.5))
    assert f_beta(0, 0) == 0
    assert gold_for_run("runs/2026-12-09_173045_long_sample.jsonl").name == \
        "long_sample.gold.toml"
    assert gold_for_run("runs/2026-12-09_173045_long_sample_2.jsonl").name == \
        "long_sample.gold.toml"                                 # same-second suffix


def test_gold_of_a_sample_whose_name_ends_with_a_number(tmp_path, monkeypatch):
    import evaluation.metrics as metrics
    monkeypatch.setattr(metrics, "SAMPLES_DIR", tmp_path)
    (tmp_path / "text_2.gold.toml").write_text("", encoding="utf-8")
    assert gold_for_run("runs/2026-12-14_120000_text_2.jsonl").name == "text_2.gold.toml"
    assert gold_for_run("runs/2026-12-14_120000_other_3.jsonl").name == "other.gold.toml"
