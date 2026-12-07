"""Ollama adapter (see D-24, D-28, D-29).

The ONLY module that knows Ollama: it translates the provider-neutral
configuration into Ollama's native API and sends the chat messages
built by llm/prompt.py. It returns the raw response, unchanged.
"""

from ollama import Client


def chat_ollama(config: dict, messages: list[dict]):
    """Send `messages` to the Ollama model set in the config; return the raw response.

    Generic settings come from config["llm"], Ollama-specific ones from
    config["llm"]["ollama"].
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

    # --- D. Call the model and return the response -------------------------
    return client.chat(
        model=ollama_cfg["model"],
        messages=messages,
        think=llm_cfg["reasoning"],      # our "reasoning" -> Ollama "think"
        format="json",                   # step 4: replaced by a JSON schema
        options=options,
    )
