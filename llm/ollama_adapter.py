"""Ollama adapter (see D-24, D-28, D-29, D-31).

The ONLY module that knows Ollama: it translates the provider-neutral
configuration into Ollama's native API, sends the chat messages built by
llm/prompt.py with the output JSON schema, and returns an LLMReply.
"""

from ollama import Client

from llm.schema import LLMReply


def _seconds(nanoseconds: int | None) -> float:
    """Convert an Ollama duration (nanoseconds) to seconds."""
    return (nanoseconds or 0) / 1e9


def chat_ollama(config: dict, messages: list[dict], schema: dict) -> LLMReply:
    """Send `messages` to the Ollama model set in the config.

    `schema` is the JSON schema the answer must follow. Generic settings
    come from config["llm"], Ollama-specific ones from config["llm"]["ollama"].
    """
    # --- A. Read the settings ----------------------------------------------
    llm_cfg = config["llm"]
    ollama_cfg = llm_cfg["ollama"]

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

    # --- D. Call the model -------------------------------------------------
    response = client.chat(
        model=ollama_cfg["model"],
        messages=messages,
        think=llm_cfg["reasoning"],      # our "reasoning" -> Ollama "think"
        format=schema,                   # constrained output (S-09)
        options=options,
    )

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
