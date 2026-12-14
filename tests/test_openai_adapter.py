"""D-53/D-56: the generic OpenAI-compatible adapter, against a fake server.

httpx.MockTransport receives the real request built by the adapter, so the
tests check what is sent (body, key header) and how every answer or error
of a provider is translated. No network, no key needed.
"""

import json

import httpx
import pytest

import llm.analyze as analyze_module
import llm.openai_adapter as adapter
from llm.analyze import ProviderError, analyze, list_models
from llm.config import load_config
from llm.providers import select_provider

SCHEMA = {"type": "object"}
MESSAGES = [{"role": "user", "content": "hi"}]
GOOD = json.dumps({"has_errors": False, "suggestions": []})


def config_for(provider="gemini", model="gemini-test", **profile_changes):
    config = load_config("config/default.toml")
    config["document"]["format"] = "md"
    select_provider(config, provider, model)
    config["llm"][provider].update(profile_changes)
    return config


@pytest.fixture
def server(monkeypatch, tmp_path):
    """A fake provider: set `server.reply` (status, json, headers); see `server.requests`."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))         # no real keys file
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-123")

    class Server:
        requests = []
        reply = (200, {"choices": [{"message": {"content": GOOD}}],
                       "usage": {"prompt_tokens": 50, "completion_tokens": 7}}, {})

        def handle(self, request):
            self.requests.append(request)
            if isinstance(self.reply, Exception):
                raise self.reply
            status, body, headers = self.reply
            return httpx.Response(status, json=body, headers=headers)

    fake = Server()
    monkeypatch.setattr(adapter, "TRANSPORT", httpx.MockTransport(fake.handle))
    return fake


def sent(server):
    return json.loads(server.requests[-1].content)


# --- what is sent ---------------------------------------------------------------------
def test_request_body_and_key(server):
    reply = adapter.chat_openai_compatible(config_for(), MESSAGES, SCHEMA)
    request = server.requests[-1]
    assert str(request.url) == ("https://generativelanguage.googleapis.com/v1beta/openai"
                                "/chat/completions")
    assert request.headers["authorization"] == "Bearer test-key-123"
    body = sent(server)
    assert body["model"] == "gemini-test" and body["messages"] == MESSAGES
    assert body["temperature"] == 0.0 and body["seed"] == 42
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == SCHEMA
    assert body["presence_penalty"] == 0.0     # sent also when 0: servers' defaults differ
    assert reply.content == GOOD
    assert reply.metrics["prompt_tokens"] == 50 and reply.metrics["output_tokens"] == 7


def test_optional_fields_follow_the_profile(server):
    adapter.chat_openai_compatible(config_for(send_seed=False, structured="json_object",
                                              send_presence_penalty=False), MESSAGES, SCHEMA)
    body = sent(server)
    assert "seed" not in body and body["response_format"] == {"type": "json_object"}
    assert "presence_penalty" not in body
    adapter.chat_openai_compatible(config_for(structured="none"), MESSAGES, SCHEMA)
    assert "response_format" not in sent(server)


def test_reasoning_off_is_translated_only_where_the_profile_says_so(server):
    """D-27 for the generic adapter: without it qwen3.5 on Ollama /v1 thinks for minutes."""
    adapter.chat_openai_compatible(config_for("ollama-openai", "qwen3.5:9b"), MESSAGES, SCHEMA)
    assert sent(server)["reasoning_effort"] == "none"
    adapter.chat_openai_compatible(config_for(), MESSAGES, SCHEMA)          # gemini profile
    assert "reasoning_effort" not in sent(server)
    config = config_for("ollama-openai", "qwen3.5:9b")
    config["llm"]["reasoning"] = True                                       # thinking wanted
    adapter.chat_openai_compatible(config, MESSAGES, SCHEMA)
    assert "reasoning_effort" not in sent(server)


def test_local_server_needs_no_key(server):
    adapter.chat_openai_compatible(config_for("ollama-openai", "qwen3.5:9b"), MESSAGES, SCHEMA)
    request = server.requests[-1]
    assert str(request.url) == "http://localhost:11434/v1/chat/completions"
    assert "authorization" not in request.headers


def test_missing_key_fails_before_any_request(server, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ProviderError) as error:
        adapter.chat_openai_compatible(config_for(), MESSAGES, SCHEMA)
    assert error.value.kind == "auth" and "GEMINI_API_KEY" in str(error.value)
    assert "Settings (o)" in str(error.value)
    assert server.requests == [] and error.value.stops_queue


# --- how answers and errors are translated -------------------------------------------
@pytest.mark.parametrize("status, kind, words", [
    (401, "auth", "API key rejected"),
    (403, "auth", "API key rejected"),
    (404, "model_missing", "--list-models"),
    (429, "rate_limited", "rate limit"),
    (500, "other", "status 500"),
])
def test_http_errors(server, status, kind, words):
    server.reply = (status, {"error": {"message": "provider says no"}}, {"retry-after": "7"})
    with pytest.raises(ProviderError) as error:
        adapter.chat_openai_compatible(config_for(), MESSAGES, SCHEMA)
    assert error.value.kind == kind and words in str(error.value)
    assert "provider says no" in str(error.value)                # the provider's own text
    if kind == "rate_limited":
        assert error.value.retry_after == 7.0


@pytest.mark.parametrize("exception, kind", [
    (httpx.ConnectError("refused"), "unreachable"),
    (httpx.ReadTimeout("slow"), "timeout"),
])
def test_network_errors(server, exception, kind):
    server.reply = exception
    with pytest.raises(ProviderError) as error:
        adapter.chat_openai_compatible(config_for(), MESSAGES, SCHEMA)
    assert error.value.kind == kind


def test_unexpected_answer_format(server):
    server.reply = (200, {"something": "else"}, {})
    with pytest.raises(ProviderError) as error:
        adapter.chat_openai_compatible(config_for(), MESSAGES, SCHEMA)
    assert "unexpected format" in str(error.value)


def test_list_models(server):
    server.reply = (200, {"data": [{"id": "model-b"}, {"id": "model-a"}]}, {})
    assert list_models(config_for()) == ["model-a", "model-b"]
    assert str(server.requests[-1].url).endswith("/openai/models")


# --- analyze() with the generic adapter ----------------------------------------------
def test_analyze_goes_through_the_generic_adapter(server):
    analysis = analyze(config_for(), "", "Some text.")
    assert analysis.result.has_errors is False and len(server.requests) == 1


def test_rate_limit_waits_then_succeeds(server, monkeypatch):
    waits = []
    monkeypatch.setattr(analyze_module, "SLEEP", waits.append)
    answers = [(429, {"error": {"message": "slow down"}}, {"retry-after": "3"}),
               (429, {"error": {"message": "slow down"}}, {}),
               server.reply]

    def handle(request):
        server.requests.append(request)
        status, body, headers = answers.pop(0)
        return httpx.Response(status, json=body, headers=headers)
    monkeypatch.setattr(adapter, "TRANSPORT", httpx.MockTransport(handle))
    analysis = analyze(config_for(), "", "Some text.")
    assert analysis.result.has_errors is False
    assert waits == [3.0, 10]              # Retry-After, then 5 * 2 ** 1


def test_rate_limit_gives_up_after_the_configured_waits(server, monkeypatch):
    waits = []
    monkeypatch.setattr(analyze_module, "SLEEP", waits.append)
    server.reply = (429, {"error": {"message": "quota"}}, {})
    with pytest.raises(ProviderError) as error:
        analyze(config_for(), "", "Some text.")
    assert error.value.kind == "rate_limited" and error.value.stops_queue
    assert waits == [5, 10, 20]            # rate_limit_retries = 3
    assert len(server.requests) == 4
