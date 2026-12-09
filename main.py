"""Emendatio — entry point.

Reads the command line, loads the configuration, resolves format and
language (D-39, D-40), splits the document into chunks and starts the UI.

    python main.py -f thesis.md [--format md|txt|tex] [--lang it|English|...]
    python main.py -f thesis.md --no-analyze      (interface only, no model)
    python main.py --list-languages
"""

import argparse
import sys
from pathlib import Path

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from core.options import (OptionError, format_language_table, resolve_format,
                          resolve_language)
from evaluation.runlog import RunLogger
from llm.analyze import AnalysisError, analyze
from llm.config import load_config
from ui.app import Analyzer, EmendatioApp
from ui.looks import LookError, resolve_look
from ui.settings import load_user_settings, ui_preferences, user_settings_path

REPO_DIR = Path(__file__).resolve().parent
CONFIG_FILE = REPO_DIR / "config" / "default.toml"
FORMATS_FILE = REPO_DIR / "prompts" / "formats.toml"
LANGUAGES_FILE = REPO_DIR / "prompts" / "languages.toml"

# TODO: remove before the final release, together with the default below
# (used when no file is given, to try the interface quickly).
SAMPLE_TEXT = """# The Solar System 🪐

The Solar System is the planetary system in which our Earth is located. It consists of the Sun and all the celestial bodies that orbit around it, kept in motion by its immense gravitational pull.

### The Main Planets
The planets are divided into two main categories:
* **Terrestrial planets:** Mercury, Venus, Earth, and Mars. They are relatively small, have a solid rocky surface, and are located closer to our star.
* **Gas giants:** Jupiter, Saturn, Uranus, and Neptune. They are enormous and composed mainly of gas and ice.

> "Astronomy compels the soul to look upwards and leads us from this world to another."
> *— Plato*

**Some space facts:**
1. The Sun alone contains about `99.8%` of all the mass in the entire Solar System.
2. A single day on Venus lasts longer than an entire Venusian year.
3. Saturn is not the only planet to have rings, but its rings are by far the most spectacular and visible.
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="LLM-assisted proofreading of .md / .txt files.",
        epilog="Language codes: python main.py --list-languages")
    parser.add_argument(
        "-f", "--file", type=Path,
        # TODO: make it mandatory (required=True) in the final version.
        help="file to proofread (without it, a built-in sample text is used)")
    parser.add_argument("--format", help="document format: md, txt or tex "
                        "(default: from the file extension)")
    parser.add_argument("--lang", help="language of the text: a code (e.g. it, en_GB) "
                        "or a name (default: from config/default.toml)")
    parser.add_argument("--list-languages", action="store_true",
                        help="print the accepted language codes and exit")
    parser.add_argument("--no-analyze", action="store_true",
                        help="open the interface without calling the model")
    return parser.parse_args()


def make_analyzer(config: dict, logger: RunLogger) -> Analyzer:
    """analyze() + anchoring + run log, as one function for the UI (U2)."""
    threshold = config["anchoring"]["fuzzy_threshold"]

    def analyzer(context: str, target: str):
        try:
            analysis = analyze(config, context, target)
        except AnalysisError as error:
            logger.log(context, target, error=error, case="app")
            raise
        anchors = anchor_suggestions(target, analysis.result.suggestions, threshold)
        logger.log(context, target, analysis=analysis, anchors=anchors, case="app")
        return analysis.result, anchors

    return analyzer


def choose_look(config: dict):
    """Look and mode: the user's settings (chosen in the app) over config/default.toml.

    A wrong value in the user file only gives a warning (it was written by an
    older version, or by hand): the app starts with the repository defaults.
    """
    settings, warning = load_user_settings()
    if warning:
        print(f"Warning: {warning}")
    ui = ui_preferences(config, settings)
    try:
        return resolve_look(ui.get("look"), ui.get("mode"))
    except LookError as error:
        if not settings:
            raise                                   # the error is in default.toml
        print(f"Warning: {user_settings_path()}: {error} Using config/default.toml.")
        defaults = config.get("ui", {})
        return resolve_look(defaults.get("look"), defaults.get("mode"))


def main() -> int:
    args = parse_args()
    config = load_config(CONFIG_FILE)
    languages = load_config(LANGUAGES_FILE)
    if args.list_languages:
        print(format_language_table(languages))
        return 0

    if args.file is not None:
        if not args.file.is_file():
            print(f"Error: the file '{args.file}' does not exist.")
            return 1
        source = args.file.read_text(encoding="utf-8")
        file_label = args.file.name
    else:
        source, file_label = SAMPLE_TEXT, "(sample text)"

    try:
        supported = list(load_config(FORMATS_FILE))
        doc_format = resolve_format(args.file, args.format, supported, fallback="md")
    except OptionError as error:
        print(f"Error: {error}")
        return 1
    language, warning = resolve_language(args.lang, config["document"]["language"],
                                         languages)
    if warning:
        print(f"Warning: {warning}")

    try:
        look, mode = choose_look(config)                             # D-47, D-52
    except LookError as error:
        print(f"Error in config/default.toml [ui]: {error}")
        return 1

    # Command-line values change the configuration in memory only (D-39).
    config["document"]["format"] = doc_format
    config["document"]["language"] = language

    chunks = chunk_document(source, config["chunking"]["min_words"],
                            config["chunking"]["max_words"])
    document = Document(source, chunks)
    model = config["llm"][config["llm"]["provider"]]["model"]
    analyzer = None
    if not args.no_analyze:
        label = args.file.stem if args.file is not None else "sample"
        analyzer = make_analyzer(config, RunLogger(config, label=label))
    EmendatioApp(document, doc_format, file_label, f"{model} · {language}",
                 analyzer=analyzer, look=look.name, mode=mode,
                 source_path=args.file).run()   # None for the sample: nothing to save
    return 0


if __name__ == "__main__":
    sys.exit(main())
