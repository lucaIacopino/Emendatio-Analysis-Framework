"""D-62: experiments without the interface. The model is replaced by a fake
(deterministic, or failing on request): every behaviour is checked without Ollama."""

import json
from pathlib import Path

import pytest

import evaluation.run_experiment as experiment
from core.chunking import chunk_document
from core.document import Document
from llm.analyze import Analysis, AnalysisError, ProviderError
from llm.schema import AnalysisResult, LLMReply, Suggestion

SAMPLE = "samples/long_sample.md"
UNLOAD = object()


class Calls(list):
    """The calls of the fake model; `all` has them in order with the unloads."""

    def __init__(self):
        super().__init__()
        self.all, self.unloaded = [], []

    def append(self, call):
        super().append(call)
        self.all.append(call)

    def unload(self, config):
        self.all.append(UNLOAD)
        self.unloaded.append(config["llm"][config["llm"]["provider"]]["model"])
        return True


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Private user folder, clean repository, fake model that fixes error #1."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(experiment, "git_changes", lambda: [])
    calls = Calls()
    monkeypatch.setattr(experiment, "unload_model", calls.unload)

    def fake_analyze(config, context, target):
        calls.append({"context": context, "target": target, "config": config})
        found = [Suggestion(original="has became", replacement="has become",
                            category="grammar", severity="error", explanation="e")] \
            if "has became" in target else []
        return Analysis(result=AnalysisResult(has_errors=bool(found), suggestions=found),
                        attempts=1, replies=[LLMReply(content="{}", thinking=None,
                                                      metrics={"total_s": 1.0})])
    monkeypatch.setattr(experiment, "analyze", fake_analyze)
    return tmp_path, calls


def run(tmp_path, *options, file=SAMPLE):
    return experiment.main([str(file), "--runs-dir", str(tmp_path / "runs"), *options])


def records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_repetitions_write_one_complete_log_each(setup, capsys):
    tmp_path, calls = setup
    assert run(tmp_path, "--repeat", "3") == 0
    logs = sorted((tmp_path / "runs").glob("*_long_sample*.jsonl"))
    assert len(logs) == 3                                 # never appended together
    for log in logs:
        rows = records(log)
        assert len(rows) == 12 and {r["case"] for r in rows} == {"experiment"}
    assert len(calls) == 3 * 12
    out = capsys.readouterr().out
    assert "distinct answer fingerprints: 1 over 3 run(s)" in out
    assert "1/17" in out and "partial" not in out


def test_contexts_are_the_original_previous_chunks(setup):
    tmp_path, calls = setup
    run(tmp_path)
    text = open(SAMPLE, encoding="utf-8").read()
    document = Document(text, chunk_document(text, 40, 200))
    by_text = {c.chunk.text: c.chunk.id for c in document.chunks}
    assert len(calls) == 12
    for call in calls:
        assert call["context"] == document.context_for(by_text[call["target"]])


def test_options_reach_the_configuration(setup):
    tmp_path, calls = setup
    run(tmp_path, "--lang", "en_GB", "--min-words", "80", "--max-words", "300",
        "--provider", "ollama-openai")
    config = calls[0]["config"]
    assert config["document"]["language"] == "British English"
    assert config["chunking"] == {"min_words": 80, "max_words": 300}
    assert config["llm"]["provider"] == "ollama-openai"
    assert len(calls) < 12                                 # bigger chunks: fewer of them


def test_user_settings_of_the_app_are_ignored(setup):
    tmp_path, calls = setup
    settings = tmp_path / "home" / "emendatio" / "settings.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text('[llm]\nprovider = "ollama-openai"\nmodel = "x"\n', encoding="utf-8")
    run(tmp_path)
    assert calls[0]["config"]["llm"]["provider"] == "ollama"     # config/default.toml


def test_refuses_uncommitted_code_unless_forced(setup, monkeypatch, capsys):
    tmp_path, calls = setup
    monkeypatch.setattr(experiment, "git_changes", lambda: [" M llm/analyze.py"])
    assert run(tmp_path) == 1 and calls == []
    assert "not committed" in capsys.readouterr().out
    assert run(tmp_path, "--allow-dirty") == 0 and len(calls) == 12
    monkeypatch.setattr(experiment, "git_changes", lambda: ["?? docs_thesis_log.md"])
    calls.clear()
    assert run(tmp_path) == 0 and len(calls) == 12         # other files only: fine


def test_a_failed_chunk_is_logged_and_the_run_goes_on(setup, monkeypatch):
    tmp_path, calls = setup
    original = experiment.analyze

    def sometimes(config, context, target):
        if "Accuracy and Efficiency" in target:
            raise AnalysisError("no usable answer")
        return original(config, context, target)
    monkeypatch.setattr(experiment, "analyze", sometimes)
    assert run(tmp_path) == 0
    [log] = (tmp_path / "runs").glob("*.jsonl")
    rows = records(log)
    assert len(rows) == 12 and sum(r["result"] is None for r in rows) == 1


def test_a_stopping_problem_ends_the_experiment(setup, monkeypatch, capsys):
    tmp_path, calls = setup

    def server_down(config, context, target):
        raise ProviderError("cannot reach Ollama", "unreachable")
    monkeypatch.setattr(experiment, "analyze", server_down)
    assert run(tmp_path, "--repeat", "3") == 1
    logs = list((tmp_path / "runs").glob("*.jsonl"))
    assert len(logs) == 1 and len(records(logs[0])) == 1   # stopped at once, no more runs
    out = capsys.readouterr().out
    assert "STOPPED" in out and "partial" in out


def test_every_run_starts_with_the_model_unloaded(setup):
    """D-80: the model is removed from memory before each run, the first one included."""
    tmp_path, calls = setup
    assert run(tmp_path, "--repeat", "3") == 0
    order = [None if call is UNLOAD else 1 for call in calls.all]
    assert order == ([None] + [1] * 12) * 3
    assert calls.unloaded == ["qwen3.5:9b"] * 3


def test_no_unload_leaves_the_model_as_it_is(setup, capsys):
    tmp_path, calls = setup
    assert run(tmp_path, "--repeat", "2", "--no-unload") == 0
    assert calls.unloaded == [] and len(calls) == 24
    assert "cannot remove" not in capsys.readouterr().out


def test_a_provider_that_cannot_unload_is_said_once(setup, monkeypatch, capsys):
    tmp_path, calls = setup
    monkeypatch.setattr(experiment, "unload_model", lambda config: False)
    assert run(tmp_path, "--repeat", "2") == 0 and len(calls) == 24
    assert capsys.readouterr().out.count("cannot remove the model from memory") == 1


@pytest.mark.parametrize("unload, load_s, warned", [
    (True, 0.0, True), (True, 6.87, False), (False, 0.0, False)])
def test_a_run_that_did_not_start_cold_is_said(setup, monkeypatch, capsys, unload, load_s,
                                               warned):
    """The unload was asked for, but the first call did not load the model."""
    tmp_path, calls = setup
    original = experiment.analyze

    def fake(config, context, target):
        analysis = original(config, context, target)
        analysis.replies[0].metrics["load_s"] = load_s
        return analysis
    monkeypatch.setattr(experiment, "analyze", fake)
    monkeypatch.setattr(experiment, "unload_model", lambda config: unload)
    assert run(tmp_path) == 0
    assert ("found the model already in memory" in capsys.readouterr().out) is warned


def test_warm_runs_after_a_cold_one_are_flagged(setup, monkeypatch, capsys):
    """--no-unload after `ollama stop`: the first run is cold, the second is not."""
    tmp_path, calls = setup
    original = experiment.analyze

    def fake(config, context, target):
        analysis = original(config, context, target)
        analysis.replies[0].metrics["load_s"] = 6.87 if len(calls) == 1 else 0.0
        return analysis
    monkeypatch.setattr(experiment, "analyze", fake)
    assert run(tmp_path, "--repeat", "2", "--no-unload") == 0
    out = capsys.readouterr().out
    assert out.count("mixed-start (warm)") == 1 and "Warning" not in out


@pytest.mark.parametrize("fails_at, logs", [(1, 0), (2, 1)])
def test_a_run_that_cannot_start_cold_is_not_made(setup, monkeypatch, capsys, fails_at, logs):
    tmp_path, calls = setup
    tries = []

    def unload(config):
        tries.append(1)
        if len(tries) == fails_at:
            raise ProviderError("qwen3.5:9b is still in memory", "other")
        return True
    monkeypatch.setattr(experiment, "unload_model", unload)
    assert run(tmp_path, "--repeat", "3") == 1
    assert len(calls) == 12 * logs == 12 * len(list(tmp_path.glob("runs/*.jsonl")))
    out = capsys.readouterr().out
    assert f"run {fails_at}/3: STOPPED before the start: qwen3.5:9b is still in memory" in out
    assert ("distinct answer fingerprints" in out) is bool(logs)      # the runs already made


def test_a_byte_order_mark_is_not_sent_to_the_model(setup):
    """D-87: the same requests, and so the same answers, as for the file without it."""
    tmp_path, calls = setup
    text = Path(SAMPLE).read_text(encoding="utf-8")
    marked = tmp_path / "long_sample.md"
    marked.write_bytes(("\ufeff" + text.replace("\n", "\r\n")).encode())
    assert run(tmp_path) == 0 and run(tmp_path, file=marked) == 0
    assert [(c["context"], c["target"]) for c in calls[:12]] == \
        [(c["context"], c["target"]) for c in calls[12:]]


@pytest.mark.parametrize("options, message", [
    (["--min-words", "300", "--max-words", "100"], "cannot be larger"),
    (["--repeat", "0"], "at least 1"),
    (["--provider", "grok"], "unknown provider"),
    (["--provider", "gemini"], "no model chosen"),
])
def test_bad_options(setup, capsys, options, message):
    tmp_path, calls = setup
    assert run(tmp_path, *options) == 1 and calls == []
    assert message in capsys.readouterr().out
