"""Single entry point of the llm/ layer: analyze() (see D-24, D-25, D-32).

The rest of the application calls only analyze(config, context, target):
it builds the prompt, picks the adapter of the configured provider, calls
the model, validates and checks the answer, and retries when it is not
usable. It returns a validated AnalysisResult, never raw text.
"""

import time
from dataclasses import dataclass, field

from pydantic import ValidationError

from llm.errors import AnalysisError, ProviderError
from llm.ollama_adapter import (chat_ollama, list_models_ollama, model_identity_ollama,
                                unload_model_ollama)
from llm.openai_adapter import chat_openai_compatible, list_models_openai_compatible
from llm.prompt import build_messages
from llm.schema import AnalysisResult, LLMReply

__all__ = ["ADAPTERS", "Analysis", "AnalysisError", "ProviderError", "analyze",
           "check_coherence", "list_models", "model_identity", "unload_model"]

# adapter name (the profile's "adapter" key, D-53) -> function that sends the chat
ADAPTERS = {
    "ollama": chat_ollama,
    "openai_compatible": chat_openai_compatible,
}
MODEL_LISTS = {
    "ollama": list_models_ollama,
    "openai_compatible": list_models_openai_compatible,
}
# only a server that keeps the model in its memory and lets us free it (D-80)
UNLOADERS = {
    "ollama": unload_model_ollama,
}
# only a server that says which version and which copy of the model it runs (D-85)
IDENTITIES = {
    "ollama": model_identity_ollama,
}
SLEEP = time.sleep                     # tests replace it, to not really wait


def _adapter_name(config: dict) -> str:
    name = config["llm"]["provider"]
    profile = config["llm"].get(name, {})
    return profile.get("adapter", "ollama" if name == "ollama" else "openai_compatible")


def list_models(config: dict) -> list[str]:
    """Models offered by the current provider (--list-models)."""
    return MODEL_LISTS[_adapter_name(config)](config)


def model_identity(config: dict) -> dict[str, str]:
    """What exactly answers, beyond the name of the model (D-85): "ollama_version" and
    "model_digest", each one "unknown" if the provider does not say it."""
    ask = IDENTITIES.get(_adapter_name(config))
    said = ask(config) if ask else {}
    return {key: said.get(key) or "unknown" for key in ("ollama_version", "model_digest")}


def unload_model(config: dict) -> bool:
    """Remove the model from the memory of the server, so that the next call starts
    from the same state every time (D-80). False if the provider has no way to do it."""
    unload = UNLOADERS.get(_adapter_name(config))
    if unload is None:
        return False
    unload(config)
    return True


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


def _call_with_rate_limit(adapter, config: dict, messages: list[dict], schema: dict):
    """Call the adapter; on "too many requests" wait and try again (D-56).

    Free tiers allow a few requests per minute: waiting is the right answer,
    not a failure. The wait is the provider's Retry-After if given, otherwise
    5, 10, 20... seconds, capped by rate_limit_max_wait_s. After
    rate_limit_retries waits the error is raised (and the queue stops).
    """
    llm_cfg = config["llm"]
    retries = llm_cfg.get("rate_limit_retries", 3)
    max_wait = llm_cfg.get("rate_limit_max_wait_s", 60)
    for wait_number in range(retries + 1):
        try:
            return adapter(config, messages, schema)
        except ProviderError as error:
            if error.kind != "rate_limited" or wait_number == retries:
                raise
            SLEEP(min(error.retry_after or 5 * 2 ** wait_number, max_wait))


def analyze(config: dict, context: str, target: str) -> Analysis:
    """Analyze one chunk and return a validated, coherent result.

    Raises AnalysisError if the provider is unknown or no attempt
    produced a usable answer, and ProviderError (a kind of AnalysisError)
    if the provider cannot answer at all: those are not retried (D-25, D-50).
    """
    provider = config["llm"]["provider"]
    if provider not in config["llm"]:
        raise AnalysisError(f"unknown provider: {provider!r}")
    adapter = ADAPTERS.get(_adapter_name(config))
    if adapter is None:
        raise AnalysisError(f"unknown adapter for provider {provider!r}")

    messages = build_messages(config, context, target)
    schema = AnalysisResult.model_json_schema()
    max_suggestions = config["prompt"]["max_suggestions"]
    max_attempts = 1 + config["llm"]["max_retries"]

    replies, problems = [], []
    for attempt in range(1, max_attempts + 1):
        try:
            reply = _call_with_rate_limit(adapter, _config_for_attempt(config, attempt),
                                          messages, schema)
        except ProviderError as error:            # server down, model missing, timeout, key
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
