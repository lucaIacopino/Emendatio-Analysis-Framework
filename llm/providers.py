"""Provider profiles (D-53, D-55).

A profile is a section [llm.<name>] of the configuration. It says which
adapter talks to the provider and how:

    [llm.gemini]
    adapter = "openai_compatible"     # or "ollama" (native API, D-28)
    base_url = "https://..."          # openai_compatible only
    api_key_env = "GEMINI_API_KEY"    # empty or missing: no key needed (local servers)
    model = "..."
    structured = "json_schema"        # "json_schema" | "json_object" | "none"
    send_seed = true                  # false if the provider rejects `seed`
    send_presence_penalty = true      # false if the provider rejects `presence_penalty`
    send_reasoning_effort = false     # true: `reasoning = false` is sent as reasoning_effort "none"

Providers are data, not code: a provider that speaks the OpenAI Chat
Completions protocol (the de facto standard) is added with a profile only,
e.g. in the user's own file ~/.config/emendatio/providers.toml.

Which profile and model are used, from lowest to highest priority:
config/default.toml < user settings ([llm] provider/model, chosen in the app)
< command line (--provider, --model).
"""

import tomllib
from pathlib import Path

from core.userdir import user_config_dir

ADAPTER_NAMES = ("ollama", "openai_compatible")
STRUCTURED = ("json_schema", "json_object", "none")


class ProviderConfigError(ValueError):
    """Unknown provider, unknown adapter or missing model."""


def user_profiles_path() -> Path:
    return user_config_dir() / "providers.toml"


def profile_names(config: dict) -> list[str]:
    """Every [llm.<name>] section is a profile."""
    return [name for name, value in config["llm"].items() if isinstance(value, dict)]


def current_profile(config: dict) -> tuple[str, dict]:
    name = config["llm"]["provider"]
    return name, config["llm"][name]


def load_user_profiles(config: dict, path: Path | None = None) -> str | None:
    """Add the user's own profiles ([<name>] sections) to config["llm"].

    Returns a warning if the file cannot be read (the app starts anyway).
    A user profile with the name of a built-in one replaces it.
    """
    path = path or user_profiles_path()
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as f:
            profiles = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as error:
        return f"ignored {path}: {error}"
    for name, profile in profiles.items():
        if isinstance(profile, dict):
            config["llm"][name] = {"adapter": "openai_compatible", **profile}
    return None


def select_provider(config: dict, provider: str | None = None,
                    model: str | None = None, require_model: bool = True) -> None:
    """Choose profile and model (in memory), then check that they can work.

    require_model=False for --list-providers / --list-models, which are used
    precisely to find a model before one is chosen.

    Raises ProviderConfigError with a message that says what to do.
    """
    names = profile_names(config)
    if provider is not None:
        key = provider.strip().lower()
        if key not in names:
            raise ProviderConfigError(f"unknown provider '{provider}'. "
                                      f"Available: {', '.join(names)} (--list-providers).")
        config["llm"]["provider"] = key
    name, profile = current_profile(config)
    if name not in names:
        raise ProviderConfigError(f"[llm] provider = '{name}' has no [llm.{name}] section.")
    adapter = profile.get("adapter", "ollama" if name == "ollama" else "openai_compatible")
    if adapter not in ADAPTER_NAMES:
        raise ProviderConfigError(f"[llm.{name}] adapter = '{adapter}': "
                                  f"use one of {', '.join(ADAPTER_NAMES)}.")
    profile["adapter"] = adapter
    if adapter == "openai_compatible" and not profile.get("base_url"):
        raise ProviderConfigError(f"[llm.{name}] needs base_url (the provider's API address).")
    if profile.get("structured", "json_schema") not in STRUCTURED:
        raise ProviderConfigError(f"[llm.{name}] structured must be one of "
                                  f"{', '.join(STRUCTURED)}.")
    if model is not None:
        profile["model"] = model.strip()
    if require_model and not profile.get("model"):
        raise ProviderConfigError(f"no model chosen for '{name}': use --model NAME "
                                  f"(see --list-models --provider {name}).")
