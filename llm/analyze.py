"""Single entry point of the llm/ layer: analyze() (see D-24, D-25, D-32).

The rest of the application calls only analyze(config, context, target):
it builds the prompt, picks the adapter of the configured provider, calls
the model, validates and checks the answer, and retries when it is not
usable. It returns a validated AnalysisResult, never raw text.
"""

from dataclasses import dataclass, field

from pydantic import ValidationError

from llm.errors import AnalysisError, ProviderError
from llm.ollama_adapter import chat_ollama
from llm.prompt import build_messages
from llm.schema import AnalysisResult, LLMReply

__all__ = ["ADAPTERS", "Analysis", "AnalysisError", "ProviderError", "analyze",
           "check_coherence"]

# provider name (config["llm"]["provider"]) -> adapter function
ADAPTERS = {
    "ollama": chat_ollama,
}


@dataclass
class Analysis:
    """Outcome of analyze(): the result plus what is needed for the logs."""

    result: AnalysisResult
    attempts: int                                  # 1 = first try succeeded
    replies: list[LLMReply] = field(default_factory=list)   # every attempt
    problems: list[str] = field(default_factory=list)       # why attempts failed


def check_coherence(result: AnalysisResult, max_suggestions: int) -> list[str]:
    """Return the problems of a schema-valid answer (empty list = usable)."""
    problems = []
    if result.has_errors and not result.suggestions:
        problems.append("has_errors is true but the suggestion list is empty")
    if not result.has_errors and result.suggestions:
        problems.append("has_errors is false but there are suggestions")
    if len(result.suggestions) > max_suggestions:
        problems.append(f"{len(result.suggestions)} suggestions, limit is {max_suggestions}")
    for i, s in enumerate(result.suggestions, start=1):
        if not s.original.strip():
            problems.append(f"suggestion {i}: empty 'original'")
    return problems


def _config_for_attempt(config: dict, attempt: int) -> dict:
    """First attempt: config as it is. Retries: retry temperature and a new seed.

    With temperature 0 decoding is greedy, so repeating the same request
    would return the same answer: a retry must change something (D-32).
    """
    if attempt == 1:
        return config
    llm_cfg = dict(config["llm"])
    llm_cfg["temperature"] = llm_cfg["retry_temperature"]
    llm_cfg["seed"] = llm_cfg["seed"] + attempt - 1
    return {**config, "llm": llm_cfg}


def analyze(config: dict, context: str, target: str) -> Analysis:
    """Analyze one chunk and return a validated, coherent result.

    Raises AnalysisError if the provider is unknown or no attempt
    produced a usable answer, and ProviderError (a kind of AnalysisError)
    if the provider cannot answer at all: those are not retried (D-25, D-50).
    """
    provider = config["llm"]["provider"]
    adapter = ADAPTERS.get(provider)
    if adapter is None:
        raise AnalysisError(f"unknown provider: {provider!r}")

    messages = build_messages(config, context, target)
    schema = AnalysisResult.model_json_schema()
    max_suggestions = config["prompt"]["max_suggestions"]
    max_attempts = 1 + config["llm"]["max_retries"]

    replies, problems = [], []
    for attempt in range(1, max_attempts + 1):
        try:
            reply = adapter(_config_for_attempt(config, attempt), messages, schema)
        except ProviderError as error:            # server down, model missing, timeout
            error.replies, error.problems = replies, problems   # earlier attempts, for the log
            raise
        replies.append(reply)

        try:
            result = AnalysisResult.model_validate_json(reply.content)
        except ValidationError as error:
            problems.append(f"attempt {attempt}: invalid answer "
                            f"({error.error_count()} schema errors)")
            continue

        attempt_problems = check_coherence(result, max_suggestions)
        if attempt_problems:
            problems.extend(f"attempt {attempt}: {p}" for p in attempt_problems)
            continue

        return Analysis(result=result, attempts=attempt,
                        replies=replies, problems=problems)

    raise AnalysisError(f"no usable answer after {max_attempts} attempts: "
                        + "; ".join(problems), replies, problems)
