"""Unit tests for evaluation/runlog.py (no model needed). Run: pytest"""

import json

from core.anchor import anchor_suggestions
from evaluation.runlog import RunLogger, start_state
from llm.analyze import Analysis, AnalysisError, ProviderError
from llm.config import load_config
from llm.schema import AnalysisResult, LLMReply, Suggestion

CONFIG = load_config("config/default.toml")
TARGET = "The results shows that it works."


def make_analysis() -> Analysis:
    suggestion = Suggestion(original="results shows", replacement="results show",
                            category="grammar", severity="error", explanation="test")
    reply = LLMReply(content="{...}", thinking=None, metrics={"total_s": 1.0})
    return Analysis(result=AnalysisResult(has_errors=True, suggestions=[suggestion]),
                    attempts=1, replies=[reply])


def read_records(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_success_record_has_everything(tmp_path):
    logger = RunLogger(CONFIG, label="test", runs_dir=tmp_path)
    analysis = make_analysis()
    anchors = anchor_suggestions(TARGET, analysis.result.suggestions)
    logger.log("ctx", TARGET, analysis=analysis, anchors=anchors, case="one")

    [record] = read_records(logger.path)
    assert record["case"] == "one"
    assert record["input"] == {"context": "ctx", "target": TARGET}
    assert record["prompt_version"] == CONFIG["prompt"]["version"]
    assert len(record["prompt_hash"]) == 12
    assert record["config"]["llm"]["temperature"] == CONFIG["llm"]["temperature"]
    assert record["attempts"][0]["metrics"]["total_s"] == 1.0
    assert record["result"]["suggestions"][0]["original"] == "results shows"
    assert record["anchors"] == [{"suggestion": 0, "outcome": "exact",
                                  "start": 4, "end": 17, "score": 1.0}]
    assert record["error"] is None


def test_state_of_the_model_at_the_start():
    """D-81: from the loading time of the first call, never guessed."""
    def state(*metrics):
        return start_state({"attempts": [{"metrics": m} for m in metrics]})
    assert state({"load_s": 1.0}) == "cold" and state({"load_s": 0.99}) == "warm"
    assert state({"load_s": 0}) == "warm"                       # 0 is a value
    assert state({"load_s": None}) == "unknown" and state(None) == "unknown"
    assert state({"total_s": 20.0}) == "unknown"                # slow: not a proof
    assert state({"load_s": 13.21}, {"load_s": 0.0}) == "cold"  # first try, then a retry
    assert state() == "unknown" and start_state({}) == "unknown"     # failed: no answer


def test_every_record_says_how_the_run_started(tmp_path):
    def log(name, *loads):
        logger = RunLogger(CONFIG, label=name, runs_dir=tmp_path)
        for load_s in loads:
            analysis = make_analysis()
            analysis.replies[0].metrics["load_s"] = load_s
            logger.log("", TARGET, analysis=analysis)
        return [r["start_state"] for r in read_records(logger.path)]
    assert log("cold", 6.87, 0.0, 0.0) == ["cold"] * 3          # the first call decides
    assert log("warm", 0.0, 6.87) == ["warm"] * 2               # loaded again later
    logger = RunLogger(CONFIG, label="failed", runs_dir=tmp_path)
    logger.log("", TARGET, error=ProviderError("no answer", "timeout"))
    analysis = make_analysis()
    analysis.replies[0].metrics["load_s"] = 6.87
    logger.log("", TARGET, analysis=analysis)
    assert [r["start_state"] for r in read_records(logger.path)] == ["unknown"] * 2


def test_failure_record_keeps_attempts(tmp_path):
    logger = RunLogger(CONFIG, label="test", runs_dir=tmp_path)
    reply = LLMReply(content="not json", thinking=None, metrics={})
    error = AnalysisError("no usable answer", [reply], ["attempt 1: invalid answer"])
    logger.log("", TARGET, error=error)

    [record] = read_records(logger.path)
    assert record["result"] is None and record["anchors"] == []
    assert record["attempts"][0]["content"] == "not json"
    assert record["problems"] == ["attempt 1: invalid answer"]
    assert record["error"] == "no usable answer"
    assert record["error_kind"] == "no_usable_answer"


def test_provider_failure_records_its_kind(tmp_path):
    logger = RunLogger(CONFIG, label="test", runs_dir=tmp_path)
    logger.log("", TARGET, error=ProviderError("no answer within 120 s", "timeout"))
    [record] = read_records(logger.path)
    assert record["error_kind"] == "timeout" and record["attempts"] == []


def test_one_line_per_call(tmp_path):
    logger = RunLogger(CONFIG, label="test", runs_dir=tmp_path)
    for _ in range(3):
        logger.log("", TARGET, analysis=make_analysis())
    assert len(read_records(logger.path)) == 3


def test_record_lists_the_changed_files(tmp_path):
    """D-60: the list behind "-dirty", so that a run can be judged precisely."""
    logger = RunLogger(CONFIG, label="test", runs_dir=tmp_path)
    logger.log("", TARGET, error=AnalysisError("x"))
    [record] = read_records(logger.path)
    assert isinstance(record["git_changes"], list)
    assert record["git_commit"].endswith("-dirty") == bool(record["git_changes"])


def test_two_runs_in_the_same_second_get_two_files(tmp_path):
    """Never append a run to another one (found in the test helper, D-60)."""
    first = RunLogger(CONFIG, label="same", runs_dir=tmp_path)
    first.log("", TARGET, error=AnalysisError("x"))
    second = RunLogger(CONFIG, label="same", runs_dir=tmp_path)
    if second.path.stem[:17] == first.path.stem[:17]:        # same second: suffix
        assert second.path != first.path and second.path.stem.endswith("_same_2")
    second.log("", TARGET, error=AnalysisError("y"))
    assert len(read_records(first.path)) == 1 and len(read_records(second.path)) == 1
