"""The external editor (D-68, D-76): which one, and one session with it.

The text goes through a temporary file, in a private folder removed at the end.
The file has the name of the document, so the editor shows it and picks its
syntax colours. The original file is never opened.
"""

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from core.textfile import EncodingError, read_text_file, write_text_file

# Supported editors and how they start in a terminal. All of them accept
# "+LINE FILE" to open the file at a line.
EDITORS = {
    "vim": ["vim"],
    "nano": ["nano"],
    "micro": ["micro"],
    "emacs": ["emacs", "-nw"],          # -nw: in the terminal, not in a window
}
AUTO = "auto"                           # follow $VISUAL / $EDITOR
FALLBACK = "nano"


class EditorError(Exception):
    """The editor could not be used, or its text could not be read."""


def resolve_editor(setting: str | None, environment=None) -> str:
    """Name of the editor: the one chosen in Settings, else $VISUAL or $EDITOR if it
    is a supported one, else nano."""
    environment = os.environ if environment is None else environment
    chosen = (setting or "").strip().lower()
    if chosen in EDITORS:
        return chosen
    for variable in ("VISUAL", "EDITOR"):
        try:
            words = shlex.split(environment.get(variable, ""))
        except ValueError:                              # unbalanced quotes
            continue
        if words and Path(words[0]).name in EDITORS:    # e.g. "/usr/bin/vim -u NONE"
            return Path(words[0]).name
    return FALLBACK


def is_installed(name: str) -> bool:
    return shutil.which(EDITORS[name][0]) is not None


def check_installed(name: str) -> None:
    if not is_installed(name):
        others = [other for other in EDITORS if is_installed(other)]
        raise EditorError(f"{name} is not installed. " + (
            f"Choose {' or '.join(others)} in Settings (o)." if others else
            f"Install it, or one of: {', '.join(EDITORS)}."))


def edit_text(text: str, line: int, name: str, file_name: str = "text.txt") -> str:
    """Open `text` in the editor at `line` and return the text it saved.

    Closed without saving: the same text comes back. The caller must have left
    the terminal to the editor (App.suspend). If something goes wrong after
    the user has written something, the file is kept and the message says where.
    """
    check_installed(name)
    folder = Path(tempfile.mkdtemp(prefix="emendatio-"))    # readable only by the user
    path, keep = folder / Path(file_name).name, False
    try:
        write_text_file(path, text)
        try:
            code = subprocess.run([*EDITORS[name], f"+{line}", str(path)]).returncode
        except OSError as error:
            raise EditorError(f"could not start {name}: {error}") from error
        try:
            edited, _ = read_text_file(path)         # the editor may add a BOM (D-87)
        except FileNotFoundError:
            raise EditorError(f"{name} deleted the temporary file: nothing changed") from None
        except EncodingError as error:
            keep = True
            raise EditorError(f"{name} did not save the text in UTF-8 (first wrong character "
                              f"at line {error.line}): nothing changed. Save it in UTF-8. "
                              f"What it saved is still in {path}") from None
        if code != 0:                                   # e.g. ":cq" in vim: give up
            keep = edited != text
            raise EditorError(f"{name} ended with an error (code {code}): nothing changed" +
                              (f". What it saved is still in {path}" if keep else ""))
        return edited
    finally:
        if not keep:
            shutil.rmtree(folder, ignore_errors=True)
