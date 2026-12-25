"""Reading the user's file and writing the corrected one with the same line ending (D-84).

Inside the application a line always ends with "\\n" (positions, hard lines, prompt,
gold standard). A file written on Windows ends its lines with "\\r\\n": the ending is
recognised when the file is opened and used again when the corrected text is saved,
so that the two files differ only where something was corrected.
"""

from pathlib import Path


def line_ending(raw: str) -> str:
    """Line ending of a text read as it is: "\\n" or "\\r\\n" (the most used, if the
    file mixes them)."""
    windows = raw.count("\r\n")
    return "\r\n" if windows > raw.count("\n") - windows else "\n"


def read_text_file(path: Path) -> tuple[str, str]:
    """(text with "\\n" only, line ending of the file)."""
    raw = path.read_text(encoding="utf-8", newline="")
    return raw.replace("\r\n", "\n").replace("\r", "\n"), line_ending(raw)


def write_text_file(path: Path, text: str, ending: str) -> None:
    path.write_text(text, encoding="utf-8", newline=ending)
