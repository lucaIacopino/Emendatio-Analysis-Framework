"""D-96: when the application closes, nothing of its own stays on disk. The real program,
in a real (pseudo) terminal, with a private home and a private folder for temporary files."""

import fcntl
import os
import pty
import re
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TEXT = "# One\n\nSome text.\n"


class Session:
    """`python main.py -f thesis.md` in a terminal of its own."""

    def __init__(self, home: Path, editor: str):
        self.home, self.output = home, b""
        for name in ("bin", "tmp", "work"):
            (home / name).mkdir()
        nano = home / "bin" / "nano"
        nano.write_text(f'#!/bin/sh\necho $$ > {home}/editor\n{editor}\n')
        nano.chmod(0o755)
        (home / "work" / "thesis.md").write_text(TEXT, encoding="utf-8")
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 130, 0, 0))
        environment = {
            "PATH": f"{home}/bin:{os.environ['PATH']}", "HOME": str(home),
            "TMPDIR": str(home / "tmp"), "TERM": "xterm-256color", "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "XDG_CONFIG_HOME": str(home / ".config")}
        self.process = subprocess.Popen(
            [sys.executable, str(REPO / "main.py"), "-f", "thesis.md", "--no-analyze"],
            cwd=home / "work", env=environment, stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True)
        os.close(slave)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while data := os.read(self.master, 65536):
                self.output += data
        except OSError:
            pass                                            # the terminal is closed

    def wait_for(self, condition):
        end = time.monotonic() + 30
        while not condition():
            assert time.monotonic() < end and self.process.poll() is None, self.output[-2000:]
            time.sleep(0.05)

    def shows(self, text: str) -> bool:
        """`text` was written on the screen, whatever its colours."""
        return text in re.sub(rb"\x1b\[[0-9;?]*[A-Za-z]", b"", self.output).decode(errors="replace")

    def press(self, key: str):
        os.write(self.master, key.encode())

    def temporary(self):
        return list((self.home / "tmp").rglob("*"))

    def editor_closed(self) -> bool:
        pid = int((self.home / "editor").read_text())
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        os.kill(pid, signal.SIGKILL)
        return False

    def files(self):
        """Every file of the session, hidden ones included."""
        return {str(p.relative_to(self.home)) for p in self.home.rglob("*") if p.is_file()} \
            - {"bin/nano", "editor"}


@pytest.fixture
def session(tmp_path):
    started = []

    def start(editor):
        started.append(Session(tmp_path, editor))
        started[0].wait_for(lambda: started[0].shows("Some text."))
        return started[0]
    yield start
    for s in started:
        s.process.kill()
        s.process.wait()
        os.close(s.master)


def test_a_session_with_the_editor_leaves_the_corrected_file_only(session):
    s = session('echo "New text." >> "$2"')
    s.press("x")
    s.wait_for(lambda: s.shows("Text updated from nano"))
    s.press("s")
    s.wait_for(lambda: s.shows("Save anyway"))              # never analyzed
    s.press("s")
    s.wait_for(lambda: (s.home / "work" / "thesis.corrected.md").exists())
    s.press("q")
    assert s.process.wait(timeout=30) == 0
    assert s.files() == {"work/thesis.md", "work/thesis.corrected.md"}
    assert s.temporary() == [] and not (s.home / ".config").exists()


def test_the_text_of_an_editor_that_failed_stays_until_the_end(session):
    s = session('echo "New text." >> "$2"; exit 1')
    s.press("x")
    s.wait_for(lambda: s.shows("External editor"))
    [folder, file] = s.temporary()
    assert file.read_text() == TEXT + "New text.\n"
    s.press("q")
    assert s.process.wait(timeout=30) == 0
    assert s.temporary() == [] and s.files() == {"work/thesis.md"}


@pytest.mark.parametrize("number", [signal.SIGHUP, signal.SIGTERM])
def test_the_terminal_is_closed_with_the_editor_open(session, number):
    """The editor too is closed, and what it writes when it closes is removed."""
    s = session('trap \'echo x > "$(dirname "$2")/recovery"; exit 1\' TERM HUP\n'
                'touch "$HOME/open"; while :; do sleep 0.05; done')
    s.press("x")
    s.wait_for((s.home / "open").exists)
    assert len(s.temporary()) == 2
    s.process.send_signal(number)
    assert s.process.wait(timeout=30) == -number            # it ends as it would without us
    assert s.temporary() == [] and s.editor_closed()


def test_an_editor_that_does_not_close(session):
    s = session('trap "" TERM HUP; touch "$HOME/open"; while :; do sleep 0.05; done')
    s.press("x")
    s.wait_for((s.home / "open").exists)
    s.process.send_signal(signal.SIGHUP)
    assert s.process.wait(timeout=30) == -signal.SIGHUP
    assert s.temporary() == [] and s.editor_closed()
