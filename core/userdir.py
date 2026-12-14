"""Per-user configuration folder (XDG Base Directory convention).

$XDG_CONFIG_HOME/emendatio, default ~/.config/emendatio. It holds what
belongs to the user and never to the repository: settings (D-52), API keys
(D-54) and the user's own provider profiles (D-55).
"""

import os
from pathlib import Path


def user_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "emendatio"
