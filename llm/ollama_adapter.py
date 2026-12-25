"""Ollama adapter (see D-24, D-28, D-29, D-31, D-80, D-85).

The ONLY module that knows Ollama: it translates the provider-neutral
configuration into Ollama's native API, sends the chat messages built by
llm/prompt.py with the output JSON schema, and returns an LLMReply.
Ollama's own exceptions are translated into ProviderError here (D-50).
"""

import time
from contextlib import contextmanager

import httpx
from ollama import Client, ResponseError

from llm.errors import ProviderError
from llm.schema import LLMReply


UNLOAD_TIMEOUT_S = 30          # freeing the memory takes a moment after the request
POLL_S = 0.2
SLEEP = time.sleep             # tests replace it, to not really wait
IDENTITY_TIMEOUT_S = 5         # two small questions to a server that has just answered


def _seconds(nanoseconds: int | None) -> float:
    """Convert an Ollama duration (nanoseconds) to seconds."""
    return (nanoseconds or 0) / 1e9


@contextmanager
def _provider_errors(llm_cfg: dict, profile: dict):
    """Translate the errors of a call to Ollama into ProviderError (D-50)."""
    model = profile["model"]
    try:
        yield
    except ConnectionError:                  # raised by the library for httpx.ConnectError
        raise ProviderError(f"cannot reach Ollama at {profile['host']}: is it running? "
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
    with _provider_errors(llm_cfg, ollama_cfg):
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


def _listed_name(model: str) -> str:
    """The name in the lists of Ollama: "name" is there as "name:latest" (a ":" before
    a "/" is a port, not a tag)."""
    return model if ":" in model.rsplit("/")[-1] else f"{model}:latest"


def model_identity_ollama(config: dict) -> dict[str, str | None]:
    """Version of the server and digest of the model of the current profile (D-85);
    None for what cannot be known. Never raises: a run must not be lost for this.

    Neither request touches the model in memory, so the answers do not change (D-80).
    """
    llm_cfg = config["llm"]
    profile = llm_cfg[llm_cfg["provider"]]
    host, version, digest = profile["host"], None, None
    try:
        url = host if "://" in host else f"http://{host}"
        reply = httpx.get(f"{url.rstrip('/')}/api/version", timeout=IDENTITY_TIMEOUT_S)
        version = reply.json()["version"]
    except Exception:                               # whatever it is, it is not known
        pass
    try:
        listed = _listed_name(profile["model"])
        models = Client(host=host, timeout=IDENTITY_TIMEOUT_S).list().models
        digest = next((m.digest for m in models if m.model == listed), None)
    except Exception:
        pass
    return {"ollama_version": version or None, "model_digest": digest or None}


def unload_model_ollama(config: dict) -> None:
    """Remove the model of the current profile from memory, like `ollama stop` (D-80).

    A request without a prompt and with keep_alive 0 asks for it; Ollama answers
    before the memory is free, so the list of the loaded models is read until the
    model is gone. Raises ProviderError if it does not go away.
    """
    llm_cfg = config["llm"]
    profile = llm_cfg[llm_cfg["provider"]]
    model = profile["model"]
    listed = _listed_name(model)
    client = Client(host=profile["host"], timeout=llm_cfg["timeout_s"])
    with _provider_errors(llm_cfg, profile):
        client.generate(model=model, keep_alive=0)
        for _ in range(round(UNLOAD_TIMEOUT_S / POLL_S)):
            if listed not in [m.model for m in client.ps().models]:
                return
            SLEEP(POLL_S)
    raise ProviderError(f"{model} is still in memory {UNLOAD_TIMEOUT_S} s after the request "
                        "to unload it: is another program using it?", "other")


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
