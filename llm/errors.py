"""Errors of the llm/ layer (D-25, D-50).

AnalysisError: the model answered, but no answer was usable (or the
configuration is wrong). ProviderError: the provider could not answer at
all. Adapters translate their library's exceptions into ProviderError, so
the rest of the application never sees Ollama (or OpenAI) exceptions.
"""

from llm.schema import LLMReply


class AnalysisError(Exception):
    """No usable answer after all attempts (or a configuration problem).

    Keeps the replies and the problems of the failed attempts, so that
    they can still be written to the experiment log (D-22).
    """

    def __init__(self, message: str, replies: list[LLMReply] | None = None,
                 problems: list[str] | None = None):
        super().__init__(message)
        self.replies = replies or []
        self.problems = problems or []


class ProviderError(AnalysisError):
    """The provider could not answer. `kind` says why:

    - "unreachable":   server not running / wrong host     -> every chunk would fail
    - "model_missing": the configured model is not installed -> every chunk would fail
    - "timeout":       no answer within timeout_s            -> only this chunk failed
    - "other":         any other error reported by the provider
    """

    STOPS_QUEUE = {"unreachable", "model_missing"}

    def __init__(self, message: str, kind: str = "other"):
        super().__init__(message)
        self.kind = kind

    @property
    def stops_queue(self) -> bool:
        """True if analyzing the next chunks would fail in the same way."""
        return self.kind in self.STOPS_QUEUE
