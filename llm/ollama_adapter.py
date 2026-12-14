"""Ollama adapter (see D-24, D-28, D-29, D-31).

The ONLY module that knows Ollama: it translates the provider-neutral
configuration into Ollama's native API, sends the chat messages built by
llm/prompt.py with the output JSON schema, and returns an LLMReply.
Ollama's own exceptions are translated into ProviderError here (D-50).
"""

import httpx
from ollama import Client, ResponseError

from llm.errors import ProviderError
from llm.schema import LLMReply


def _seconds(nanoseconds: int | None) -> float:
    """Convert an Ollama duration (nanoseconds) to seconds."""
    return (nanoseconds or 0) / 1e9


def chat_ollama(config: dict, messages: list[dict], schema: dict) -> LLMReply:
    """Send `messages` to the Ollama model set in the config.

    `schema` is the JSON schema the answer must follow. Generic settings
    come from config["llm"], Ollama-specific ones from the current profile
    config["llm"][<provider>] (usually [llm.ollama], D-55).
    """
    # --- A. Read the settings ----------------------------------------------
    llm_cfg = config["llm"]
    ollama_cfg = llm_cfg[llm_cfg["provider"]]

    # --- B. Create the client (where and how long to wait) -----------------
    client = Client(
        host=ollama_cfg["host"],
        timeout=llm_cfg["timeout_s"],    # our "timeout_s" -> httpx "timeout"
    )

    # --- C. Translate the generic settings into Ollama options -------------
    options = {
        "temperature": llm_cfg["temperature"],
        "seed": llm_cfg["seed"],
        "presence_penalty": llm_cfg["presence_penalty"],
        "num_ctx": ollama_cfg["num_ctx"],
    }

    # --- D. Call the model (errors translated, D-50) -----------------------
    model, host = ollama_cfg["model"], ollama_cfg["host"]
    try:
        response = client.chat(
            model=model,
            messages=messages,
            think=llm_cfg["reasoning"],      # our "reasoning" -> Ollama "think"
            format=schema,                   # constrained output (S-09)
            options=options,
        )
    except ConnectionError:                  # raised by the library for httpx.ConnectError
        raise ProviderError(f"cannot reach Ollama at {host}: is it running? "
                            "(sudo systemctl start ollama)", "unreachable") from None
    except httpx.TimeoutException:
        raise ProviderError(f"no answer from {model} within {llm_cfg['timeout_s']} s "
                            "(timeout_s in config/default.toml)", "timeout") from None
    except ResponseError as error:
        if error.status_code == 404:
            raise ProviderError(f"model '{model}' not found in Ollama: "
                                f"ollama pull {model}", "model_missing") from None
        raise ProviderError(f"Ollama error: {error.error} "
                            f"(status {error.status_code})", "other") from None

    # --- E. Translate the response into the provider-neutral LLMReply ------
    return LLMReply(
        content=response.message.content or "",
        thinking=response.message.thinking,
        metrics={
            "prompt_tokens": response.prompt_eval_count,
            "output_tokens": response.eval_count,
            "load_s": _seconds(response.load_duration),
            "prompt_s": _seconds(response.prompt_eval_duration),
            "output_s": _seconds(response.eval_duration),
            "total_s": _seconds(response.total_duration),
        },
    )


def list_models_ollama(config: dict) -> list[str]:
    """Models installed in the Ollama server of the current profile (--list-models)."""
    llm_cfg = config["llm"]
    profile = llm_cfg[llm_cfg["provider"]]
    client = Client(host=profile["host"], timeout=llm_cfg["timeout_s"])
    try:
        return sorted(m.model for m in client.list().models)
    except ConnectionError:
        raise ProviderError(f"cannot reach Ollama at {profile['host']}: is it running? "
                            "(sudo systemctl start ollama)", "unreachable") from None
