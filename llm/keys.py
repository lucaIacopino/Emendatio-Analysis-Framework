"""API keys (D-21, D-54).

Where a key is looked for, in order:
  1. the environment variable named by the profile (api_key_env), e.g. GEMINI_API_KEY;
  2. the per-user file ~/.config/emendatio/keys.toml (readable only by the user),
     written by the app (Settings) or by the terminal prompt in main.py.
A key is never written in the repository, in the configuration or in a run log;
it is never accepted as a command-line argument (shell history, process list).
"""

import json
import os
import tomllib
from pathlib import Path

from core.userdir import user_config_dir


def keys_path() -> Path:
    return user_config_dir() / "keys.toml"


def needs_key(profile: dict) -> bool:
    """A profile needs a key unless api_key_env is missing or empty (local servers)."""
    return bool(profile.get("api_key_env"))


def _read_keys(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as f:
            return tomllib.load(f).get("keys", {})
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def find_api_key(name: str, profile: dict, path: Path | None = None) -> tuple[str | None, str]:
    """(key, where it was found). where: "env:VAR", "file", "not needed" or "missing"."""
    if not needs_key(profile):
        return "", "not needed"
    variable = profile["api_key_env"]
    if os.environ.get(variable):
        return os.environ[variable], f"env:{variable}"
    key = _read_keys(path or keys_path()).get(name)
    if isinstance(key, str) and key:
        return key, "file"
    return None, "missing"


def save_api_key(name: str, key: str, path: Path | None = None) -> Path:
    """Store a key in the per-user file, created with permissions 600 (owner only)."""
    path = path or keys_path()
    keys = _read_keys(path)
    keys[name] = key.strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ("# Emendatio API keys - private, never share or commit this file\n[keys]\n"
            + "".join(f"{json.dumps(n)} = {json.dumps(k)}\n" for n, k in sorted(keys.items())))
    # Create (or truncate) with mode 600 *before* writing: the key is never readable by others.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o600)                     # also if the file existed with other permissions
    return path
