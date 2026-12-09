"""C-06 / D-50: provider failures become clear ProviderErrors; the app reacts by kind.
No Ollama needed: the client is replaced by a fake that raises the real exceptions."""

import asyncio

import httpx
import pytest
from ollama import ResponseError

import llm.analyze as analyze_module
import llm.ollama_adapter as adapter_module
from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from llm.analyze import AnalysisError, ProviderError, analyze
from llm.config import load_config
from llm.schema import AnalysisResult, LLMReply, Suggestion
from ui.app import EmendatioApp

CONFIG = load_config("config/default.toml")
CONFIG["document"]["format"] = "md"


def fake_client(exception):
    class FakeClient:
        def __init__(self, host, timeout):
            pass

        def chat(self, **kwargs):
            raise exception
    return FakeClient


@pytest.mark.parametrize("exception, kind, hint", [
    (ConnectionError("Failed to connect to Ollama."), "unreachable", "systemctl start ollama"),
    (ResponseError('{"error": "model \\"qwen3.5:9b\\" not found"}', 404),
     "model_missing", "ollama pull qwen3.5:9b"),
    (httpx.ReadTimeout("timed out"), "timeout", "timeout_s"),
    (ResponseError("out of memory", 500), "other", "out of memory"),
])
def test_adapter_translates_ollama_errors(monkeypatch, exception, kind, hint):
    monkeypatch.setattr(adapter_module, "Client", fake_client(exception))
    with pytest.raises(ProviderError) as error:
        adapter_module.chat_ollama(CONFIG, [], {})
    assert error.value.kind == kind
    assert hint in str(error.value)
    assert isinstance(error.value, AnalysisError)       # callers that know only that still work


def test_provider_errors_are_not_retried_and_keep_earlier_replies(monkeypatch):
    calls = []

    def adapter(config, messages, schema):
        calls.append(1)
        if len(calls) == 1:
            return LLMReply(content="not json", thinking=None, metrics={})
        raise ProviderError("no answer", "timeout")

    monkeypatch.setitem(analyze_module.ADAPTERS, "ollama", adapter)
    with pytest.raises(ProviderError) as error:
        analyze(CONFIG, "", "Some text.")
    assert len(calls) == 2                               # invalid answer retried, timeout not
    assert len(error.value.replies) == 1                 # the first reply goes to the run log
    assert "invalid answer" in error.value.problems[0]


# --- the app reacts by kind ------------------------------------------------------------
SOURCE = "First chunk of text.\n\nSecond chunk of text.\n\nThird chunk of text.\n"


def run_app(analyzer, check):
    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=analyzer)
        app.notes = []
        notify = app.notify
        app.notify = lambda message, **kw: (app.notes.append(message), notify(message, **kw))
        async with app.run_test(size=(120, 36)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            check(app, [c.state for c in document.chunks])
    asyncio.run(main())


def fails_on(word, exception):
    def analyzer(context, target):
        if word in target:
            raise exception
        return AnalysisResult(has_errors=False, suggestions=[]), []
    return analyzer


def test_missing_model_stops_the_queue_and_says_what_to_do():
    def check(app, states):
        assert states == ["error", "pending", "pending"]
        assert any("ollama pull" in n and "Ctrl+R" in n for n in app.notes)
    run_app(fails_on("First", ProviderError("model 'x' not found in Ollama: ollama pull x",
                                            "model_missing")), check)


def test_timeout_fails_only_that_chunk():
    def check(app, states):
        assert states == ["clean", "error", "clean"]
        assert "within" in app.document.chunks[1].error
    run_app(fails_on("Second", ProviderError("no answer from m within 120 s", "timeout")),
            check)


def test_an_unexpected_error_does_not_close_the_app():
    def check(app, states):
        assert states == ["clean", "error", "clean"]
        assert "unexpected error: KeyError" in app.document.chunks[1].error
    run_app(fails_on("Second", KeyError("bug")), check)


def test_details_pane_explains_how_to_restart_after_a_stop():
    """The notification disappears after a while; the details pane keeps saying
    what happened and that Ctrl+R restarts the analysis once the problem is solved."""
    state = {"down": True}

    def analyzer(context, target):
        if state["down"]:
            raise ProviderError("cannot reach Ollama at http://localhost:11434", "unreachable")
        return AnalysisResult(has_errors=False, suggestions=[]), []

    async def main():
        document = Document(SOURCE, chunk_document(SOURCE, min_words=1, max_words=200))
        app = EmendatioApp(document, "md", "t.md", "m", analyzer=analyzer)
        async with app.run_test(size=(120, 36)) as pilot:
            await app.workers.wait_for_complete()
            await pilot.pause()
            details = lambda: str(app.query_one("#details").render())
            assert "Ctrl+R" in details() and "Ollama started again" in details()   # failed chunk
            await pilot.press("down")                                            # a pending one
            await pilot.pause()
            assert "cannot reach Ollama" in details() and "Ctrl+R" in details()
            state["down"] = False                                                # Ollama is back
            await pilot.press("ctrl+r")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert app.stopped_reason is None and "Ctrl+R" not in details()
            assert [c.state for c in document.chunks] == ["clean", "clean", "clean"]
    asyncio.run(main())


def test_details_pane_offers_a_retry_for_a_single_failed_chunk():
    def check(app, states):
        app.set_active(1)
        assert "try this chunk again" in str(app.query_one("#details").render())
    run_app(fails_on("Second", ProviderError("no answer from m within 120 s", "timeout")),
            check)
