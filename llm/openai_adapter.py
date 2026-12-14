"""Generic adapter for every provider that speaks the OpenAI Chat Completions
protocol (D-53): OpenAI, Gemini, and any other with a profile (Grok,
Perplexity, Groq, OpenRouter, a local Ollama at /v1, ...).

The request is the same for all of them; what differs is only data in the
profile: base_url, model, the name of the key's environment variable, and
which optional fields the provider understands (`structured`, `send_seed`).
A field the provider does not support is simply not sent: the schema is also
written in the prompt and every answer is validated anyway (D-25, Q-10).

Written with httpx (already a dependency) rather than a provider SDK: one
small, readable function, and every exception is translated into
ProviderError here, like the Ollama adapter (D-50).
"""

import time

import httpx

from llm.errors import ProviderError
from llm.keys import find_api_key
from llm.schema import LLMReply

TRANSPORT: httpx.BaseTransport | None = None     # tests replace it with a fake server


def _profile(config: dict) -> tuple[str, dict, dict]:
    llm_cfg = config["llm"]
    name = llm_cfg["provider"]
    return name, llm_cfg, llm_cfg[name]


def _headers(name: str, profile: dict) -> dict:
    """Authorization header with the key, if the profile needs one."""
    key, _ = find_api_key(name, profile)
    if key is None:
        raise ProviderError(f"no API key for '{name}': set {profile['api_key_env']} "
                            "or add it in Settings (o)", "auth")
    return {"Authorization": f"Bearer {key}"} if key else {}


def _url(profile: dict, path: str) -> str:
    return profile["base_url"].rstrip("/") + path


def _error_message(response: httpx.Response) -> str:
    """The provider's own error text, when it sends one (OpenAI error envelope)."""
    try:
        data = response.json()
        error = data[0] if isinstance(data, list) else data
        error = error.get("error", error)
        return error.get("message", str(error)) if isinstance(error, dict) else str(error)
    except ValueError:
        return response.text[:200]


def _check(response: httpx.Response, name: str, model: str) -> None:
    """Translate an HTTP error status into ProviderError (D-50, D-56)."""
    status = response.status_code
    if status < 400:
        return
    detail = _error_message(response)
    if status in (401, 403):
        raise ProviderError(f"API key rejected by '{name}' (status {status}): {detail}", "auth")
    if status == 404:
        raise ProviderError(f"model '{model}' not found at '{name}' (or wrong base_url): "
                            f"{detail} — see --list-models", "model_missing")
    if status == 429:
        retry_after = response.headers.get("retry-after")
        try:
            seconds = float(retry_after) if retry_after else None
        except ValueError:
            seconds = None
        raise ProviderError(f"too many requests to '{name}' (rate limit): {detail}",
                            "rate_limited", retry_after=seconds)
    raise ProviderError(f"'{name}' error (status {status}): {detail}", "other")


def _send(method: str, url: str, name: str, model: str, timeout: float, **kwargs) -> httpx.Response:
    try:
        with httpx.Client(timeout=timeout, transport=TRANSPORT) as client:
            response = client.request(method, url, **kwargs)
    except httpx.ConnectError:
        raise ProviderError(f"cannot reach '{name}' at {url}: check the connection "
                            "and base_url", "unreachable") from None
    except httpx.TimeoutException:
        raise ProviderError(f"no answer from {model} within {timeout} s "
                            "(timeout_s in config/default.toml)", "timeout") from None
    _check(response, name, model)
    return response


def build_body(config: dict, messages: list[dict], schema: dict) -> dict:
    """The request body: generic settings translated, optional fields only if supported."""
    name, llm_cfg, profile = _profile(config)
    body = {"model": profile["model"], "messages": messages,
            "temperature": llm_cfg["temperature"]}
    if profile.get("send_seed", True):
        body["seed"] = llm_cfg["seed"]
    if profile.get("send_presence_penalty", True):
        # Always sent, also when 0: a server may use the *model's* default instead of
        # 0 (qwen3.5 on Ollama: 1.5), which changes the answers (found in the live test).
        body["presence_penalty"] = llm_cfg["presence_penalty"]
    if profile.get("send_reasoning_effort", False) and not llm_cfg.get("reasoning", False):
        # Our generic `reasoning = false` (D-27) in the protocol's words. Without it a
        # thinking model (e.g. qwen3.5 on Ollama /v1) reasons for minutes first.
        body["reasoning_effort"] = "none"
    structured = profile.get("structured", "json_schema")
    if structured == "json_schema":
        body["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "analysis_result", "schema": schema,
            "strict": profile.get("strict", False)}}
    elif structured == "json_object":
        body["response_format"] = {"type": "json_object"}
    return body


def chat_openai_compatible(config: dict, messages: list[dict], schema: dict) -> LLMReply:
    """Send `messages` to the current profile and return a provider-neutral LLMReply."""
    name, llm_cfg, profile = _profile(config)
    headers = _headers(name, profile)
    body = build_body(config, messages, schema)
    started = time.monotonic()
    response = _send("POST", _url(profile, "/chat/completions"), name, profile["model"],
                     llm_cfg["timeout_s"], json=body, headers=headers)
    elapsed = time.monotonic() - started
    try:
        data = response.json()
        message = data["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError(f"'{name}' answered in an unexpected format: "
                            f"{response.text[:200]}", "other") from None
    usage = data.get("usage") or {}
    return LLMReply(
        content=message.get("content") or "",
        # reasoning text, if the provider returns it (names differ between providers)
        thinking=message.get("reasoning_content") or message.get("reasoning") or None,
        metrics={"prompt_tokens": usage.get("prompt_tokens"),
                 "output_tokens": usage.get("completion_tokens"),
                 "total_s": round(elapsed, 3)},
    )


def list_models_openai_compatible(config: dict) -> list[str]:
    """Model names offered by the provider (GET /models), for --list-models."""
    name, llm_cfg, profile = _profile(config)
    response = _send("GET", _url(profile, "/models"), name, profile.get("model", ""),
                     llm_cfg["timeout_s"], headers=_headers(name, profile))
    try:
        return sorted(m["id"] for m in response.json()["data"])
    except (ValueError, KeyError, TypeError):
        raise ProviderError(f"'{name}' returned an unexpected model list", "other") from None
