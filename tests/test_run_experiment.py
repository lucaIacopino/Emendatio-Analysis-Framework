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
    assert len(calls) == 1 + 3 * 12                       # the warm-up, then the runs
    out = capsys.readouterr().out
    assert "distinct answer fingerprints: 1 over 3 run(s)" in out
    assert "1/17" in out and "partial" not in out


def test_contexts_are_the_original_previous_chunks(setup):
    tmp_path, calls = setup
    run(tmp_path)
    text = open(SAMPLE, encoding="utf-8").read()
    document = Document(text, chunk_document(text, 40, 200))
    by_text = {c.chunk.text: c.chunk.id for c in document.chunks}
    assert len(calls) == 13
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
    assert run(tmp_path, "--allow-dirty") == 0 and len(calls) == 13
    monkeypatch.setattr(experiment, "git_changes", lambda: ["?? docs_thesis_log.md"])
    calls.clear()
    assert run(tmp_path) == 0 and len(calls) == 13         # other files only: fine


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
    assert run(tmp_path, "--repeat", "3", "--no-warm-up") == 1
    logs = list((tmp_path / "runs").glob("*.jsonl"))
    assert len(logs) == 1 and len(records(logs[0])) == 1   # stopped at once, no more runs
    out = capsys.readouterr().out
    assert "STOPPED" in out and "partial" in out


def test_the_warm_up_is_the_last_chunk_once_and_never_logged(setup, capsys):
    """D-80: every run starts right after the last chunk of the text, the first too."""
    tmp_path, calls = setup
    assert run(tmp_path, "--repeat", "2") == 0
    first, last = calls[0], calls[12]                      # warm-up, end of the first run
    assert (first["context"], first["target"]) == (last["context"], last["target"])
    assert first["target"] != calls[1]["target"]
    assert first["config"] == last["config"]
    for log in (tmp_path / "runs").glob("*.jsonl"):
        rows = records(log)
        assert len(rows) == 12 and all(r["warm_up"] is True for r in rows)
        assert rows[0]["input"]["target"] == calls[1]["target"]
    assert "warm-up (not logged)" in capsys.readouterr().out


def test_without_warm_up(setup, capsys):
    tmp_path, calls = setup
    assert run(tmp_path, "--no-warm-up") == 0 and len(calls) == 12
    [log] = (tmp_path / "runs").glob("*.jsonl")
    assert all(r["warm_up"] is False for r in records(log))
    assert "warm-up" not in capsys.readouterr().out


def failing_first_call(monkeypatch, error):
    """The fake model fails at the first call only: the warm-up."""
    original, seen = experiment.analyze, []

    def fake(config, context, target):
        seen.append(target)
        if len(seen) == 1:
            raise error
        return original(config, context, target)
    monkeypatch.setattr(experiment, "analyze", fake)


@pytest.mark.parametrize("error, done", [
    (ProviderError("no answer within 120 s", "timeout"), False),
    (AnalysisError("no usable answer"), True),             # it answered: it is in memory
])
def test_the_log_says_if_the_warm_up_was_really_done(setup, monkeypatch, capsys, error, done):
    tmp_path, calls = setup
    failing_first_call(monkeypatch, error)
    assert run(tmp_path) == 0
    [log] = (tmp_path / "runs").glob("*.jsonl")
    rows = records(log)
    assert len(rows) == 12 and {r["warm_up"] for r in rows} == {done}
    assert ("warm-up failed" in capsys.readouterr().out) is not done


def test_a_stopping_problem_at_the_warm_up_leaves_no_log(setup, monkeypatch, capsys):
    tmp_path, calls = setup
    failing_first_call(monkeypatch, ProviderError("cannot reach Ollama", "unreachable"))
    assert run(tmp_path, "--repeat", "3") == 1
    assert calls == [] and not list(tmp_path.glob("runs/*.jsonl"))
    assert "STOPPED at the warm-up: cannot reach Ollama" in capsys.readouterr().out


def test_a_text_with_nothing_to_analyze_needs_no_warm_up(setup):
    tmp_path, calls = setup
    code = tmp_path / "code.md"
    code.write_text("```\nx = 1\n```\n", encoding="utf-8")
    config = experiment.prepare_config(experiment.parse_args([str(code)]))
    assert experiment.warm_up(config, code.read_text(encoding="utf-8")) is False
    assert calls == []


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
