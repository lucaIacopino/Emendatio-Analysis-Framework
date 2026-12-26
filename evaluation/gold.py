"""Gold standard of a sample: the errors inserted on purpose (D-57).

A gold file sits next to its text (samples/<name>.gold.toml) and lists, for
each inserted error, its position in the text, narrowed to the words that
change (effective edit, D-37), and the accepted corrections. The metrics
compare the model's suggestions with it by position (lesson of the first
real run: matching by text reported 16/17 instead of 17/17).

Loading checks that the gold still fits its text: the text's SHA-256 must be
the one recorded (if the text changed, every position may be wrong) and every
span must contain the recorded original. A gold that does not fit is refused
with a clear error instead of producing wrong metrics.
"""

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from core.textfile import EncodingError, read_text_file


class GoldError(ValueError):
    """The gold file is malformed or does not fit its text."""


@dataclass(frozen=True)
class InsertedError:
    id: int
    start: int                 # characters from the start of the text (0-based)
    end: int                   # excluded
    original: str              # text[start:end]
    expected: tuple[str, ...]  # accepted texts for the span ("" = delete it)
    category: str
    fragment: str = ""         # as listed for humans in samples/README.md
    note: str = ""


@dataclass
class Gold:
    path: Path
    source_path: Path
    text: str
    errors: list[InsertedError] = field(default_factory=list)


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_gold(path: str | Path) -> Gold:
    """Read a gold file and its text; raise GoldError if they do not fit."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except UnicodeDecodeError:
        raise GoldError(f"the file '{path}' is not saved in UTF-8") from None
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise GoldError(f"cannot read {path}: {error}") from None
    for key in ("source", "source_sha256", "error"):
        if key not in data:
            raise GoldError(f"{path.name}: missing '{key}'")
    source_path = path.parent / data["source"]
    try:
        text, _ = read_text_file(source_path)        # the text the app sees
    except EncodingError as error:
        raise GoldError(str(error)) from None
    except OSError as error:
        raise GoldError(f"{path.name}: cannot read its text {source_path}: {error}") from None
    if text_sha256(text) != data["source_sha256"]:
        raise GoldError(f"{source_path.name} changed after {path.name} was written: "
                        "positions may be wrong, update the gold first")

    errors = []
    for entry in data["error"]:
        try:
            error = InsertedError(
                id=int(entry["id"]), start=int(entry["start"]), end=int(entry["end"]),
                original=entry["original"], expected=tuple(entry["expected"]),
                category=entry["category"], fragment=entry.get("fragment", ""),
                note=entry.get("note", ""))
        except (KeyError, TypeError, ValueError) as problem:
            raise GoldError(f"{path.name}: malformed error entry {entry}: {problem}") from None
        if not 0 <= error.start <= error.end <= len(text):
            raise GoldError(f"{path.name}: error {error.id} is outside the text")
        if text[error.start:error.end] != error.original:
            raise GoldError(f"{path.name}: error {error.id}: the text at {error.start}:"
                            f"{error.end} is {text[error.start:error.end]!r}, "
                            f"not {error.original!r}")
        if not error.expected:
            raise GoldError(f"{path.name}: error {error.id} has no expected correction")
        errors.append(error)

    errors.sort(key=lambda e: e.start)
    ids = [e.id for e in errors]
    if len(set(ids)) != len(ids):
        raise GoldError(f"{path.name}: duplicated error ids")
    for before, after in zip(errors, errors[1:]):
        if after.start < before.end:
            raise GoldError(f"{path.name}: errors {before.id} and {after.id} overlap")
    return Gold(path=path, source_path=source_path, text=text, errors=errors)
