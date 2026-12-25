"""Reading the user's file and writing the corrected one in the same way (D-84, D-87).

Two things of a file are not text, and the application never sees them:
- how its lines end: "\\n" (Linux, macOS) or "\\r\\n" (Windows). Inside the
  application a line always ends with "\\n";
- the byte order mark (BOM), an invisible character that some Windows programs put
  at the start of a UTF-8 file. With it, "# Introduction" on the first line would
  not start with "#" and would not be a title.
So positions, hard lines, chunks and prompt are the same as for a file without them.
They are remembered when the file is opened and put back when the corrected text is
saved: the two files differ only where something was corrected.
"""

from pathlib import Path
from typing import NamedTuple

BOM = "\ufeff"


class FileStyle(NamedTuple):
    """What a file has around its text."""

    ending: str = "\n"
    bom: bool = False


def line_ending(raw: str) -> str:
    """Line ending of a text read as it is: "\\n" or "\\r\\n" (the most used, if the
    file mixes them)."""
    windows = raw.count("\r\n")
    return "\r\n" if windows > raw.count("\n") - windows else "\n"


def read_text_file(path: Path) -> tuple[str, FileStyle]:
    """(text with "\\n" only and no byte order mark, how the file was written)."""
    raw = path.read_text(encoding="utf-8", newline="")
    text = raw.removeprefix(BOM)                # only the one at the start is a mark
    style = FileStyle(line_ending(raw), text != raw)
    return text.replace("\r\n", "\n").replace("\r", "\n"), style


def write_text_file(path: Path, text: str, style: FileStyle = FileStyle()) -> None:
    path.write_text((BOM if style.bom else "") + text, encoding="utf-8", newline=style.ending)
