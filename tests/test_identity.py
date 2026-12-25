"""D-85: the run log says which version of Ollama and which copy of the model answered.
The real Ollama client talks to a small fake server; no Ollama needed."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import evaluation.runlog as runlog
from evaluation.runlog import RunLogger
from llm.analyze import ProviderError, model_identity
from llm.config import load_config
from llm.providers import select_provider
from tests.test_runlog import TARGET, make_analysis, read_records

UNKNOWN = {"ollama_version": "unknown", "model_digest": "unknown"}


@pytest.fixture
def server():
    """A fake Ollama: `answers` = {path: data, or a status code for an error}."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.server.asked.append(self.path)
            answer = self.server.answers.get(self.path, 404)
            status, data = (answer, {"error": "no"}) if isinstance(answer, int) else (200, answer)
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    fake = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    fake.asked = []
    fake.answers = {"/api/version": {"version": "0.40.11"}, "/api/tags": {"models": [
        {"model": "mistral:latest", "name": "mistral:latest", "digest": "bbb222"},
        {"model": "qwen3.5:4b", "name": "qwen3.5:4b", "digest": "ccc333"},
        {"model": "qwen3.5:9b", "name": "qwen3.5:9b", "digest": "aaa111"}]}}
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    yield fake
    fake.shutdown()
    fake.server_close()


def config_for(server, model="qwen3.5:9b", scheme="http://"):
    config = load_config("config/default.toml")
    select_provider(config)
    config["llm"]["ollama"].update(host=f"{scheme}127.0.0.1:{server.server_port}", model=model)
    return config


@pytest.mark.parametrize("scheme", ["http://", ""])            # Ollama accepts both
@pytest.mark.parametrize("model, digest", [("qwen3.5:9b", "aaa111"), ("mistral", "bbb222"),
                                           ("not-installed", "unknown")])
def test_what_ollama_says(server, model, digest, scheme):
    assert model_identity(config_for(server, model, scheme)) == {
        "ollama_version": "0.40.11", "model_digest": digest}
    assert sorted(server.asked) == ["/api/tags", "/api/version"]    # nothing else: no model used


def test_one_missing_answer_does_not_hide_the_other(server):
    server.answers["/api/version"] = 500
    assert model_identity(config_for(server)) == UNKNOWN | {"model_digest": "aaa111"}
    server.answers = {"/api/version": {"version": "0.40.11"}, "/api/tags": 500}
    assert model_identity(config_for(server)) == UNKNOWN | {"ollama_version": "0.40.11"}
    for strange in ({}, [], {"version": None}):
        server.answers["/api/version"] = strange
        assert model_identity(config_for(server)) == UNKNOWN


def test_it_never_stops_a_run():
    config = load_config("config/default.toml")
    select_provider(config)
    config["llm"]["ollama"]["host"] = "http://127.0.0.1:9"          # nobody there
    assert model_identity(config) == UNKNOWN


def test_other_adapters_do_not_say_it(server):
    config = config_for(server)
    config["llm"]["provider"] = "ollama-openai"       # same server, generic protocol
    assert model_identity(config) == UNKNOWN and server.asked == []


def logged(logger):
    return [(r["ollama_version"], r["model_digest"]) for r in read_records(logger.path)]


def test_every_record_has_it_and_ollama_is_asked_once(server, tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "model_identity", model_identity)
    logger = RunLogger(config_for(server), runs_dir=tmp_path)
    assert server.asked == []                                       # not before the first call
    for _ in range(3):
        logger.log("", TARGET, analysis=make_analysis())
    assert logged(logger) == [("0.40.11", "aaa111")] * 3
    assert len(server.asked) == 2


def test_not_asked_without_an_answer_and_asked_again_if_not_known(server, tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "model_identity", model_identity)
    logger = RunLogger(config_for(server), runs_dir=tmp_path)
    logger.log("", TARGET, error=ProviderError("no answer within 120 s", "timeout"))
    assert server.asked == []                                       # it would wait again
    version = server.answers.pop("/api/version")
    logger.log("", TARGET, analysis=make_analysis())
    server.answers["/api/version"] = version
    logger.log("", TARGET, analysis=make_analysis())
    logger.log("", TARGET, error=ProviderError("no answer within 120 s", "timeout"))
    assert logged(logger) == [("unknown", "unknown"), ("unknown", "aaa111"),
                              ("0.40.11", "aaa111"), ("0.40.11", "aaa111")]


def test_the_model_can_change_in_settings_during_a_run(server, tmp_path, monkeypatch):
    monkeypatch.setattr(runlog, "model_identity", model_identity)
    config = config_for(server)
    logger = RunLogger(config, runs_dir=tmp_path)
    logger.log("", TARGET, analysis=make_analysis())
    config["llm"]["ollama"]["model"] = "qwen3.5:4b"
    logger.log("", TARGET, analysis=make_analysis())
    config["llm"]["provider"] = "ollama-openai"
    logger.log("", TARGET, analysis=make_analysis())
    assert [digest for _, digest in logged(logger)] == ["aaa111", "ccc333", "unknown"]
