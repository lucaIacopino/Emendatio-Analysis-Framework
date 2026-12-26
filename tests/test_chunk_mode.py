"""Chunk mode in the new interface, from the command line to the run log (D-65).

Everything is real (main, chunking, prompt, validation, anchoring, run log,
metrics) except the model: a fake adapter that answers with the gold standard
of the sample, like a perfect corrector."""

import asyncio
import json
import subprocess
import sys

import pytest

import llm.analyze as analyze_module
import main
from evaluation.gold import load_gold
from evaluation.metrics import evaluate, read_run
from evaluation.runlog import RunLogger
from llm.schema import LLMReply
from tests.ui_helpers import canvas, pane_text, side_text, summary_text

SAMPLE = "samples/long_sample.md"
GOLD = load_gold("samples/long_sample.gold.toml")
TEXT = open(SAMPLE, encoding="utf-8").read()


def quote(error):
    """The words of an error with one word on each side, like a model would quote."""
    start = max(TEXT.rfind(space, 0, error.start - 1) for space in " \n") + 1
    end = min(TEXT.find(space, error.end + 1) for space in " \n")
    before, after = TEXT[start:error.start], TEXT[error.end:end]
    return start, end, before + TEXT[error.start:error.end] + after, \
        before + error.expected[0] + after


def perfect_model(config, messages, schema):
    """An adapter: finds the target in the prompt and returns its errors as JSON."""
    target = messages[1]["content"].split("<target>")[1].split("</target>")[0].strip()
    position = TEXT.find(target)
    found = []
    for error in GOLD.errors:
        start, end, original, replacement = quote(error)
        if position >= 0 and position <= start and end <= position + len(target):
            found.append({"original": original, "replacement": replacement,
                          "category": "grammar", "severity": "error",
                          "explanation": f"Error {error.id}."})
    return LLMReply(content=json.dumps({"has_errors": bool(found), "suggestions": found}),
                    thinking=None, metrics={"total_s": 0.0})


@pytest.fixture
def start(tmp_path, monkeypatch):
    """Runs `python main.py ARGS` with the fake model and a headless terminal."""
    monkeypatch.setitem(analyze_module.ADAPTERS, "ollama", perfect_model)
    loggers = []

    def logger(config, label):
        loggers.append(RunLogger(config, label=label, runs_dir=tmp_path / "runs"))
        return loggers[-1]
    monkeypatch.setattr(main, "RunLogger", logger)

    def run(args, test):
        def headless(app):
            async def go():
                async with app.run_test(size=(130, 40)) as pilot:
                    await app.workers.wait_for_complete()
                    await pilot.pause()
                    await test(app, pilot)
            asyncio.run(go())
        monkeypatch.setattr(main.EmendatioApp, "run", headless)
        monkeypatch.setattr(sys, "argv", ["main.py", *args])
        assert main.main() == 0
        path = loggers[-1].path if loggers else None
        loggers.clear()
        return path
    return run


def lines_with_grep(words):
    """Hard lines of `words` according to grep, not to our own code."""
    out = subprocess.run(["grep", "-nF", words, SAMPLE], capture_output=True, text=True)
    return [int(row.split(":")[0]) for row in out.stdout.splitlines()]


def test_the_name_of_the_file_is_in_the_title_and_in_the_run_log(start, capsys):
    """The run log finds its gold standard by this name."""
    async def check(app, pilot):
        assert app.file_label == "long_sample.md" and app.base_title.startswith("long_sample.md")
    log = start(["-f", SAMPLE, "--log"], check)
    assert log.name.endswith("_long_sample.jsonl")
    assert f"Run log: {log}" in capsys.readouterr().out


def test_without_the_option_there_is_no_run_log(start, tmp_path, capsys):
    """D-96: the same analysis, but no file."""
    async def check(app, pilot):
        assert len(app.document.suggestions) == 17
    assert start(["-f", SAMPLE], check) is None
    assert not (tmp_path / "runs").exists() and "Run log" not in capsys.readouterr().out


def test_an_analysis_that_fails_without_a_run_log(start, monkeypatch):
    def broken(config, messages, schema):
        return LLMReply(content="not JSON", thinking=None, metrics={"total_s": 0.0})
    monkeypatch.setitem(analyze_module.ADAPTERS, "ollama", broken)

    async def check(app, pilot):
        texts = [c for c in app.document.chunks if c.chunk.kind == "text"]
        assert texts and all(c.state == "error" for c in texts)
        assert not any("NoneType" in c.error for c in texts)        # the error of the model
    assert start(["-f", SAMPLE], check) is None
    assert start(["-f", SAMPLE, "--log"], check) is not None


def test_every_result_is_tied_to_its_line(start):
    async def check(app, pilot):
        document = app.document
        assert len(document.suggestions) == 17 == len(GOLD.errors)
        shown = [int(row.split()[0][1:]) for row in summary_text(app)
                 if row.strip().startswith("L")]
        assert shown == [TEXT.count("\n", 0, e.start) + 1 for e in GOLD.errors]
        for error, line in zip(GOLD.errors, shown):
            if "\n" not in error.fragment and TEXT.count(error.fragment) == 1:
                assert lines_with_grep(error.fragment) == [line], error.fragment
        # in the pane: the number of the row where the hard line of each error starts
        rows, number = canvas(app), None
        numbered = {}
        for n, _, side in rows:
            number = n or number
            if side.startswith(("●", "▌")):
                numbered.setdefault(int(number), []).append(side)
        assert set(numbered) == set(shown)
    start(["-f", SAMPLE], check)


def test_a_whole_review_from_the_first_error_to_the_saved_file(start, tmp_path):
    copy = tmp_path / "long_sample.md"
    copy.write_text(TEXT, encoding="utf-8")
    expected = TEXT
    for error in sorted(GOLD.errors, key=lambda e: -e.start):
        expected = expected[:error.start] + error.expected[0] + expected[error.end:]

    async def check(app, pilot):
        await pilot.press("n") if app.current is None else None
        await pilot.press(*"a" * 17)
        await pilot.pause()
        assert pane_text(app).split() == expected.split()
        assert summary_text(app) == []
        await pilot.press("ctrl+r")                     # the chunks with a new context
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert app.open_problems() == [] and app.document.corrected_text() == expected
        await pilot.press("s", "q")
        await pilot.pause()
    start(["-f", str(copy)], check)
    assert (tmp_path / "long_sample.corrected.md").read_text(encoding="utf-8") == expected
    assert copy.read_text(encoding="utf-8") == TEXT


@pytest.mark.parametrize("mark, ending", [("", "\r\n"), ("\ufeff", "\r\n"), ("\ufeff", "\n")])
def test_a_file_written_on_windows_is_saved_as_it_was(start, tmp_path, mark, ending):
    """D-84, D-87: compared by git with the original, only the corrected lines differ."""
    def file_of(text):
        return (mark + text.replace("\n", ending)).encode()
    source, saved = tmp_path / "tesi.md", tmp_path / "tesi.corrected.md"
    source.write_bytes(file_of(TEXT))
    expected = TEXT
    for error in sorted(GOLD.errors, key=lambda e: -e.start):
        expected = expected[:error.start] + error.expected[0] + expected[error.end:]

    async def check(app, pilot):
        assert app.document.source == TEXT                  # inside: same positions,
        assert app.structure.chapters[0].title == TEXT.splitlines()[0][2:]    # and titles
        assert [int(row.split()[0][1:]) for row in summary_text(app)          # and lines
                if row.strip().startswith("L")] == \
            [TEXT.count("\n", 0, e.start) + 1 for e in GOLD.errors]
        await pilot.press("n") if app.current is None else None
        await pilot.press(*"a" * 17)
        assert app.save_now()
    log = start(["-f", str(source), "--log"], check)
    assert saved.read_bytes() == file_of(expected)
    assert source.read_bytes() == file_of(TEXT)
    sent = [r["input"]["target"] + r["input"]["context"] for r in read_run(log)]
    assert not any("\r" in text or "\ufeff" in text for text in sent)

    wrong = {TEXT.count("\n", 0, e.start) for e in GOLD.errors}
    diff = subprocess.run(["git", "diff", "--no-index", "--numstat", str(source), str(saved)],
                          capture_output=True, text=True).stdout.split()
    assert diff[:2] == [str(len(wrong))] * 2


def test_the_run_log_feeds_the_metrics_as_before(start):
    async def check(app, pilot):
        pass
    records = read_run(start(["-f", SAMPLE, "--log"], check))
    assert len(records) == 12                           # one per text chunk, code left out
    assert all(r["case"] == "app" and r["error"] is None for r in records)
    report = evaluate(records, GOLD)
    assert (report.precision, report.recall) == (1.0, 1.0)


def test_the_prompt_is_the_one_of_the_chunk_analysis(start, monkeypatch):
    """Same unit and context as before the redesign: the previous chunk (D-12)."""
    seen = []

    def spy(config, messages, schema):
        seen.append(messages[1]["content"])
        return perfect_model(config, messages, schema)
    monkeypatch.setitem(analyze_module.ADAPTERS, "ollama", spy)

    async def check(app, pilot):
        texts = [c.chunk.text for c in app.document.chunks if c.chunk.kind == "text"]
        assert len(seen) == len(texts)
        for i, prompt in enumerate(seen):
            assert texts[i] in prompt.split("<target>")[1]
            assert (texts[i - 1] if i else "") in prompt.split("<target>")[0]
    start(["-f", SAMPLE], check)


def test_plain_text_and_latex_work_too(start, tmp_path):
    plain = tmp_path / "text.txt"
    plain.write_text("# not a heading\n\nJust text.\n", encoding="utf-8")
    tex = tmp_path / "text.tex"
    tex.write_text("\\chapter{One}\n\nJust \\emph{text}.\n", encoding="utf-8")

    async def check_plain(app, pilot):
        assert not app.structure.has_headings and "Just text." in pane_text(app)

    async def check_tex(app, pilot):
        assert app.structure.chapters[0].title == "One"
        assert "Just \\emph{text}." in pane_text(app)
    start(["-f", str(plain)], check_plain)
    start(["-f", str(tex)], check_tex)


def test_the_menu_shows_the_mode(start):
    async def check(app, pilot):
        states = app.command_states()
        assert states["mode('chunk')"] == (True, True)
        assert states["mode('document')"] == (False, False)      # phase 6
        assert "not analyzed" not in side_text(app).replace("code block · not analyzed", "")
    start(["-f", SAMPLE], check)


def test_no_analyze_opens_the_text_without_calling_the_model(start):
    async def check(app, pilot):
        assert app.analyzer is None and app.document.suggestions == {}
        assert pane_text(app).startswith("# Energy-Aware Training")
        assert "↻" not in side_text(app) and "reanalyze" not in \
            [action for action, _, _ in app.available()]
    assert start(["-f", SAMPLE, "--no-analyze", "--log"], check) is None  # nothing to log


def test_the_editor_cuts_the_text_like_the_start(start, monkeypatch):
    """The chunk sizes of the configuration are used again after an external edit."""
    load = main.load_config

    def small_chunks(path):
        config = load(path)
        if "chunking" in config:
            config["chunking"] = {"min_words": 5, "max_words": 20}
        return config
    monkeypatch.setattr(main, "load_config", small_chunks)

    async def check(app, pilot):
        chunks = [item.chunk for item in app.document.chunks]
        assert len(chunks) > 30 and app.chunker(TEXT) == chunks
    start(["-f", SAMPLE, "--no-analyze"], check)
