"""D-80: the model is removed from memory before a run. The real Ollama client talks to
a small fake server, so that what is really sent is checked; no Ollama needed."""

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import llm.ollama_adapter as adapter_module
from llm.analyze import ProviderError, unload_model
from llm.config import load_config
from llm.providers import select_provider

MODEL = "qwen3.5:9b"


@pytest.fixture
def server(monkeypatch):
    """A fake Ollama. `loaded` = answers of /api/ps, one per call (the last one stays)."""
    class Server(ThreadingHTTPServer):
        requests, loaded, status = [], [[]], 200

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, data):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            self.server.requests.append((self.path, body))
            self.reply(self.server.status, {"error": "not found"} if self.server.status != 200
                       else {"model": body["model"], "response": "", "done": True,
                             "done_reason": "unload"})

        def do_GET(self):
            self.server.requests.append((self.path, None))
            names = self.server.loaded
            now = names.pop(0) if len(names) > 1 else names[0]
            self.reply(200, {"models": [{"model": n, "name": n} for n in now]})

    fake = Server(("127.0.0.1", 0), Handler)
    fake.requests, fake.loaded, fake.waits = [], [[]], []
    monkeypatch.setattr(adapter_module, "SLEEP", fake.waits.append)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    yield fake
    fake.shutdown()
    fake.server_close()


def config_for(server, model=MODEL):
    config = load_config("config/default.toml")
    select_provider(config)
    config["llm"]["ollama"].update(host=f"http://127.0.0.1:{server.server_port}", model=model)
    return config


def test_the_request_is_the_one_of_ollama_stop(server):
    """No prompt and keep_alive 0: with a prompt the model would be loaded, and answer."""
    assert unload_model(config_for(server)) is True
    path, body = server.requests[0]
    assert path == "/api/generate" and body["model"] == MODEL and body["keep_alive"] == 0
    assert not body.get("prompt")
    assert server.requests[1:] == [("/api/ps", None)] and server.waits == []


def test_it_waits_until_the_model_is_gone(server):
    server.loaded = [[MODEL, "gemma3:4b"], [MODEL], ["gemma3:4b"]]      # others may stay
    unload_model(config_for(server))
    assert [path for path, _ in server.requests].count("/api/ps") == 3
    assert server.waits == [adapter_module.POLL_S] * 2


@pytest.mark.parametrize("model, listed", [
    ("mistral", "mistral:latest"),
    ("registry:5000/team/mistral", "registry:5000/team/mistral:latest"),
    ("hf.co/team/model:Q4_K_M", "hf.co/team/model:Q4_K_M")])
def test_the_name_in_the_list_has_always_a_tag(server, model, listed):
    server.loaded = [[listed], []]
    unload_model(config_for(server, model))
    assert len(server.waits) == 1


def test_a_model_that_stays_in_memory_is_an_error(server):
    server.loaded = [[MODEL]]
    with pytest.raises(ProviderError, match="still in memory"):
        unload_model(config_for(server))
    assert sum(server.waits) == pytest.approx(adapter_module.UNLOAD_TIMEOUT_S)


def test_errors_are_translated(server):
    server.status = 404
    with pytest.raises(ProviderError) as error:
        unload_model(config_for(server))
    assert error.value.kind == "model_missing"
    config = config_for(server)
    config["llm"]["ollama"]["host"] = "http://127.0.0.1:9"              # nobody there
    with pytest.raises(ProviderError) as error:
        unload_model(config)
    assert error.value.kind == "unreachable"


def test_other_providers_cannot_do_it(server):
    config = copy.deepcopy(config_for(server))
    config["llm"]["provider"] = "ollama-openai"             # same model, generic protocol
    assert unload_model(config) is False and server.requests == []
