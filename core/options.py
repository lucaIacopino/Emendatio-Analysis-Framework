"""Resolve the document format and language from the command line (D-39, D-40).

Precedence:
- format:   --format, otherwise the file extension (never a default value:
            the extension is a certain fact about the file);
- language: --lang, otherwise config/default.toml (the usual language).
Command-line values only change the configuration in memory, never the file.
"""

from pathlib import Path


class OptionError(Exception):
    """An option that cannot be used (e.g. an unsupported format)."""


def resolve_format(file: Path | None, format_arg: str | None,
                   supported: list[str], fallback: str) -> str:
    """Format code: --format, else the extension of `file`.

    `fallback` is used only when there is no file at all (built-in sample text).
    """
    if format_arg:
        code = format_arg.lower().removeprefix(".")
        source = f"--format {format_arg}"
    elif file is not None:
        code = file.suffix.lower().removeprefix(".")
        source = (f"extension '{file.suffix}' of {file.name}" if file.suffix
                  else f"{file.name} (no extension)")
    else:
        return fallback
    if code not in supported:
        raise OptionError(f"unsupported format from {source}: "
                          f"use --format {'|'.join(supported)}")
    return code


def resolve_language(lang_arg: str | None, default: str,
                     codes: dict[str, str]) -> tuple[str, str | None]:
    """Language name for the prompt and an optional warning.

    --lang can be a code of the table (it -> Italian) or a free-text name,
    passed as is; without --lang the configured default is used.
    """
    if not lang_arg:
        return default, None
    if lang_arg in codes:
        return codes[lang_arg], None
    names = {name.lower() for name in codes.values()}
    if lang_arg.lower() in names:
        return lang_arg, None
    return lang_arg, (f"'{lang_arg}' is not a known language code or name: "
                      "it is passed to the model as is (see --list-languages)")


def format_language_table(codes: dict[str, str]) -> str:
    """Printable list of the language codes, for --list-languages."""
    width = max(len(code) for code in codes)
    lines = ["Language codes for --lang (any other value is used as a free-text name):"]
    lines += [f"  {code:<{width}}  {name}" for code, name in codes.items()]
    return "\n".join(lines)
