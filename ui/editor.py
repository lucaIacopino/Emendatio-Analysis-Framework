"""The external editor (D-68, D-76): which one, and one session with it.

The text goes through a temporary file, in a private folder removed at the end.
The file has the name of the document, so the editor shows it and picks its
syntax colours. The original file is never opened.

Nothing of this stays on disk when the application closes, however it closes (D-96).
"""

import atexit
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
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


_folders: set[Path] = set()             # the private folders that exist now
_session: subprocess.Popen | None = None        # the editor, while it is open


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


def _remove(folder: Path) -> None:
    shutil.rmtree(folder, ignore_errors=True)
    _folders.discard(folder)


def _close(session: subprocess.Popen, patience: float = 2.0) -> None:
    """End the editor and wait for it. Not with Popen.wait: this runs in a signal handler,
    while edit_text is inside that same method, which would wait for itself."""
    if session.returncode is not None:
        return
    try:
        os.kill(session.pid, signal.SIGTERM)
        end = time.monotonic() + patience
        while os.waitpid(session.pid, os.WNOHANG) == (0, 0):
            if time.monotonic() > end:
                os.kill(session.pid, signal.SIGKILL)
            time.sleep(0.05)
    except (ProcessLookupError, ChildProcessError):         # already ended
        pass


def remove_files() -> None:
    """Remove what is left of the sessions with the editor. If one is open (the terminal
    was closed), the editor is closed first: it could still write its own files."""
    if _session is not None:
        _close(_session)
    for folder in list(_folders):
        _remove(folder)


def _stopped(number: int, frame) -> None:
    """The application is stopped from outside: remove the files, then stop as before."""
    remove_files()
    signal.signal(number, signal.SIG_DFL)
    os.kill(os.getpid(), number)


def remove_files_on_exit() -> None:
    """To call once, when the application starts. A signal ends Python without running
    `finally` nor atexit: SIGHUP comes when the terminal is closed, SIGTERM from kill or
    when the computer is turned off."""
    atexit.register(remove_files)
    for number in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, _stopped)


def edit_text(text: str, line: int, name: str, file_name: str = "text.txt") -> str:
    """Open `text` in the editor at `line` and return the text it saved.

    Closed without saving: the same text comes back. The caller must have left
    the terminal to the editor (App.suspend). If something goes wrong after
    the user has written something, the file is kept until the application closes, and
    the message says where.
    """
    global _session
    check_installed(name)
    folder = Path(tempfile.mkdtemp(prefix="emendatio-"))    # readable only by the user
    _folders.add(folder)
    path, keep = folder / Path(file_name).name, False
    kept = f"What it saved can be copied, until the application is closed, from {path}"
    try:
        write_text_file(path, text)
        try:
            _session = subprocess.Popen([*EDITORS[name], f"+{line}", str(path)])
            code = _session.wait()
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
                              f"{kept}") from None
        if code != 0:                                   # e.g. ":cq" in vim: give up
            keep = edited != text
            raise EditorError(f"{name} ended with an error (code {code}): nothing changed" +
                              (f". {kept}" if keep else ""))
        return edited
    finally:
        if not keep:
            _remove(folder)
