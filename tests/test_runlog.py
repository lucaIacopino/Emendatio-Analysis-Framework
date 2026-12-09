"""Unit tests for evaluation/runlog.py (no model needed). Run: pytest"""

import json

from core.anchor import anchor_suggestions
from evaluation.runlog import RunLogger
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
