"""D-62: experiments without the interface. The model is replaced by a fake
(deterministic, or failing on request): every behaviour is checked without Ollama."""

import json

import pytest

import evaluation.run_experiment as experiment
from core.chunking import chunk_document
from core.document import Document
from llm.analyze import Analysis, AnalysisError, ProviderError
from llm.schema import AnalysisResult, LLMReply, Suggestion

SAMPLE = "samples/long_sample.md"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Private user folder, clean repository, fake model that fixes error #1."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(experiment, "git_changes", lambda: [])
    calls = []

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


def run(tmp_path, *options):
    return experiment.main([SAMPLE, "--runs-dir", str(tmp_path / "runs"), *options])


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
