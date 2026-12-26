"""D-93: the LaTeX sample, its gold standard and its traps; and the whole path of a .tex
file (chunks, prompt, protection, run log, metrics, application) with a fake model."""

import json
import re

import pytest

import evaluation.run_experiment as experiment
import llm.analyze as analyze_module
from core.chunking import chunk_document
from core.document import Document
from core.markup import forbidden_change
from core.structure import Structure
from evaluation.compare import summarize
from evaluation.gold import load_gold
from evaluation.metrics import evaluate, format_report, read_run
from evaluation.runlog import RunLogger, prompt_fingerprint
from llm.schema import LLMReply
from ui.summary import summary_rows

SAMPLE = "samples/report_sample.tex"
GOLD = load_gold("samples/report_sample.gold.toml")
TEXT = GOLD.text
CHUNKS = chunk_document(TEXT, 40, 200, "tex")

# wrong on purpose, and not to be corrected: (as it is, as a model would "correct" it)
SENT_TRAPS = [
    (r"\label{fig:resluts}", r"\label{fig:results}"), (r"\ref{fig:resluts}", r"\ref{fig:results}"),
    (r"\label{sec:experimants}", r"\label{sec:experiments}"),
    (r"\ref{sec:resluts}", r"\ref{sec:results}"),
    (r"\cite{smiht2019cache}", r"\cite{smith2019cache}"),
    (r"\bibitem{rossi2021enrgy}", r"\bibitem{rossi2021energy}"),
    ("cach-docs", "cache-docs"), ("add the the memory", "add the memory"),
    (r"$\hitrate = 0$", r"$h = 0$"), (r"\emph{cache}", "cache"),
]
HIDDEN_TRAPS = ["chekc", "befor ", "chek with", "evict_polcy", "eq:hitrte", "thous.", "A. Student"]


def quote(error):
    """The error with the words around it, on the same line, as a model would quote it."""
    start = TEXT.rfind("\n", 0, error.start) + 1
    start = max(start, TEXT.rfind(" ", 0, max(error.start - 12, 0)) + 1)
    end = min(i for i in (TEXT.find("\n", error.end), TEXT.find(" ", error.end + 1)) if i >= 0)
    before, after = TEXT[start:error.start], TEXT[error.end:end]
    return start, before + TEXT[error.start:error.end] + after, before + error.expected[0] + after


def model(config, messages, schema):
    """Finds the errors of the gold standard and falls into every trap it is shown."""
    target = messages[1]["content"].split("<target>\n")[1].split("\n</target>")[0]
    position, found = TEXT.index(target), []
    for error in GOLD.errors:
        start, original, replacement = quote(error)
        if position <= start < position + len(target):
            found.append((start, original, replacement))
    for trap, wrong in SENT_TRAPS:
        if trap in target:
            found.append((position + target.index(trap), trap, wrong))
    suggestions = [{"original": o, "replacement": r, "category": "grammar", "severity": "error",
                    "explanation": "e"} for _, o, r in sorted(found)]
    return LLMReply(content=json.dumps({"has_errors": bool(found), "suggestions": suggestions}),
                    thinking=None, metrics={"total_s": 1.0, "load_s": 0.0})


@pytest.fixture
def fake_model(monkeypatch):
    monkeypatch.setitem(analyze_module.ADAPTERS, "ollama", model)
    monkeypatch.setattr(analyze_module, "check_coherence", lambda result, limit: [])
    monkeypatch.setattr(experiment, "unload_model", lambda config: True)


# --- the text and its gold standard --------------------------------------------------------------
def test_the_gold_standard():
    assert len(GOLD.errors) == 18
    assert sum(e.category == "punctuation" for e in GOLD.errors) == 6
    inside = [e.id for e in GOLD.errors if re.search(r"\\(section|caption|footnote|emph)", e.note)]
    assert inside == [6, 10, 13, 16]


def test_every_error_is_sent_to_the_model():
    for error in GOLD.errors:
        [chunk] = [c for c in CHUNKS if c.start <= error.start and error.end <= c.end]
        assert chunk.kind == "text"


def test_every_accepted_correction_passes_the_protection():
    for error in GOLD.errors:
        for expected in error.expected:
            changed = TEXT[:error.start] + expected + TEXT[error.end:]
            assert forbidden_change(TEXT, changed, "tex") is None, (error.id, expected)


def test_every_trap_is_protected_or_never_sent():
    sent = [c.text for c in CHUNKS if c.kind == "text"]
    for trap, wrong in SENT_TRAPS:
        assert any(trap in text for text in sent)
        assert all(forbidden_change(text, text.replace(trap, wrong), "tex")
                   for text in sent if trap in text)
    for trap in HIDDEN_TRAPS:
        assert trap in TEXT and not any(trap in text for text in sent)


def test_the_readme_lists_every_error_and_trap():
    readme = open("samples/README.md", encoding="utf-8").read().split("## `report_sample.tex`")[1]
    for error in GOLD.errors:
        line = TEXT.count("\n", 0, error.start) + 1
        [row] = [r for r in readme.splitlines() if r.startswith(f"| {error.id} | {line} |")]
        assert error.original in row and f"| {error.category} |" in row
    for trap in ("fig:resluts", "sec:experimants", "sec:resluts", "smiht2019cache",
                 "rossi2021enrgy", "cach-docs", "the the memory", "chekc", "evict_polcy",
                 "eq:hitrte"):
        assert trap in readme


def test_its_structure():
    structure = Structure(TEXT, "tex")
    assert [c.title for c in structure.chapters] == [
        None, "Introduction", "Experimental Enviroment", "Results", "Conclusion"]
    assert structure.chapters[3].sections[1].title == "Limits of the Measurements"
    start, end = structure.abstract
    assert TEXT[start:end].startswith("This report studies")
    assert TEXT[start:end].endswith("queries.")


# --- the whole path ------------------------------------------------------------------------------
def test_an_experiment_with_its_metrics(tmp_path, fake_model, capsys):
    assert experiment.main([SAMPLE, "--format", "tex", "--allow-dirty",
                            "--runs-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "discarded: markup)" in out
    [path] = tmp_path.glob("*_report_sample.jsonl")
    records = read_run(path)
    assert len(records) == sum(c.kind == "text" for c in CHUNKS) == 13
    assert {r["prompt_hash"] for r in records} == {prompt_fingerprint("tex")}

    reasons = [a.get("discarded") for r in records for a in r["anchors"]]
    discarded = [reason for reason in reasons if reason]
    assert r"changes the argument of \label" in discarded and "changes a comment" in discarded
    # what the model said is all in the log: nothing is hidden from the statistics
    assert len(reasons) == sum(len(r["result"]["suggestions"]) for r in records)

    report = evaluate(records, GOLD)
    s = report.suggestions
    assert (report.precision, report.recall) == (1.0, 1.0)
    assert s["correct"] == s["anchored"] == 18 and s["markup"] == len(discarded) >= 10
    assert s["total"] == 18 + s["markup"]
    text = format_report(report)
    assert f"{s['markup']} discarded (markup)" in text
    assert r"(changes the argument of \cite)" in text

    row = summarize(path)
    assert (row["markup"], row["corrected"], row["analyzed"]) == (s["markup"], "18/18", "13/13")
    assert "edited-ctx" not in row["flags"] and "text-differs" not in row["flags"]


def test_the_application_never_shows_what_was_discarded(tmp_path, fake_model, monkeypatch):
    import asyncio

    import main
    from ui.app import EmendatioApp

    monkeypatch.setattr(main, "RunLogger", lambda config, label: RunLogger(
        config, label=label, runs_dir=tmp_path))
    seen = {}

    def run(app, **options):
        async def session():
            async with app.run_test(size=(140, 50)) as pilot:
                await app.workers.wait_for_complete()
                await pilot.pause()
                seen["document"] = app.document
                seen["notices"] = {n.text for n in app.notices()}
        asyncio.run(session())
    monkeypatch.setattr(EmendatioApp, "run", run)
    monkeypatch.setattr("sys.argv", ["main.py", "-f", SAMPLE, "--log"])
    assert main.main() == 0

    document: Document = seen["document"]
    assert [c.chunk for c in document.chunks] == CHUNKS
    assert len(document.suggestions) == 18
    words = {row.text for row in summary_rows(document, Structure(TEXT, "tex"))
             if row.kind == "error"}
    assert {"This", "Enviroment", "Avarage", "immediatly"} <= words                # D-98
    assert not any(brace in word for word in words for brace in "{}")
    for sid in document.suggestions:
        document.accept(sid)
    corrected = document.corrected_text()
    assert forbidden_change(TEXT, corrected, "tex") is None
    assert "The results show that" in corrected and r"\label{fig:resluts}" in corrected
    assert seen["notices"] == {"not prose · not analyzed"}
    [log] = tmp_path.glob("*_report_sample.jsonl")
    assert any(a.get("discarded") for r in read_run(log) for a in r["anchors"])


def test_the_text_edited_in_the_editor_is_cut_as_latex(tmp_path, monkeypatch):
    """The chunker given to the application knows the format."""
    import main

    given = {}
    monkeypatch.setattr(main, "EmendatioApp", lambda *a, **k: type("App", (), {
        "run": lambda self: given.update(k)})())
    monkeypatch.setattr("sys.argv", ["main.py", "-f", SAMPLE, "--no-analyze"])
    assert main.main() == 0
    assert [c.kind for c in given["chunker"]("One.\n\n\\[ x \\]\n")] == ["text", "code"]
