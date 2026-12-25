"""Emendatio — entry point.

Reads the command line, loads the configuration, resolves format and
language (D-39, D-40), splits the document into chunks and starts the UI.

    python main.py -f thesis.md [--format md|txt|tex] [--lang it|English|...]
    python main.py -f thesis.md --provider gemini --model NAME
    python main.py -f thesis.md --no-analyze      (interface only, no model)
    python main.py --list-languages | --list-providers | --list-models [--provider NAME]
"""

import argparse
import getpass
import os
import sys
from pathlib import Path

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from core.options import (OptionError, format_language_table, resolve_format,
                          resolve_language)
from core.textfile import FileStyle, read_text_file
from evaluation.runlog import RunLogger
from llm.analyze import AnalysisError, ProviderError, analyze, list_models
from llm.config import load_config
from llm.keys import find_api_key, keys_path, needs_key, save_api_key
from llm.providers import (ProviderConfigError, current_profile, load_user_profiles,
                           profile_names, select_provider)
from ui.app import Analyzer, EmendatioApp
from ui.looks import LookError, resolve_look
from ui.settings import (editor_option, load_user_settings, ui_preferences,
                         user_settings_path, view_options)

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
    parser.add_argument("--provider", help="provider profile, e.g. ollama, gemini, openai "
                        "(default: Settings, then config/default.toml)")
    parser.add_argument("--model", help="model name for the provider (see --list-models)")
    parser.add_argument("--list-providers", action="store_true",
                        help="print the provider profiles and whether their key is found")
    parser.add_argument("--list-models", action="store_true",
                        help="print the models offered by the provider and exit")
    return parser.parse_args()


def choose_provider(config: dict, args: argparse.Namespace, require_model: bool = True) -> None:
    """Profile and model: config/default.toml < user profiles and Settings < command line.

    Unlike the look (D-52), provider and model are experiment parameters: they
    go into the configuration, and so into every run log (D-55).
    """
    warning = load_user_profiles(config)
    if warning:
        print(f"Warning: {warning}")
    settings, _ = load_user_settings()
    saved = settings.get("llm", {})
    provider = args.provider or saved.get("provider")
    model = args.model
    if model is None and not args.provider and saved.get("model"):
        model = saved["model"]                   # the model saved with that provider
    select_provider(config, provider, model, require_model)


def ensure_api_key(config: dict) -> bool:
    """Before starting: the key of the chosen provider must be found (D-54).

    If it is missing and we are in a terminal, ask for it without echo (like
    sudo) and offer to save it in the per-user keys file. Never as an argument.
    """
    name, profile = current_profile(config)
    key, where = find_api_key(name, profile)
    if key is not None:
        return True
    print(f"No API key found for '{name}' (variable {profile['api_key_env']}, "
          f"file {keys_path()}).")
    if not sys.stdin.isatty():
        print(f"Set {profile['api_key_env']} or add the key in Settings (o).")
        return False
    key = getpass.getpass(f"Paste the API key for '{name}' (hidden, empty to cancel): ").strip()
    if not key:
        return False
    os.environ[profile["api_key_env"]] = key       # for this run only
    if input(f"Save it in {keys_path()} (readable only by you)? [y/N] ").strip().lower() == "y":
        print(f"Saved in {save_api_key(name, key)}.")
    return True


def format_provider_table(config: dict) -> str:
    """--list-providers: one line per profile, with model and where the key is."""
    current = config["llm"]["provider"]
    lines = [f"{'':2}{'provider':<15}{'adapter':<19}{'model':<24}key"]
    for name in profile_names(config):
        profile = config["llm"][name]
        _, where = find_api_key(name, profile)
        mark = "* " if name == current else "  "
        lines.append(f"{mark}{name:<15}{profile.get('adapter', '?'):<19}"
                     f"{profile.get('model') or '(none)':<24}{where}")
    lines.append("* = in use.  Your own providers: ~/.config/emendatio/providers.toml")
    return "\n".join(lines)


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


def choose_view(config: dict) -> tuple[bool, str, str]:
    """Line numbers, summary presentation and external editor: the user's choice over
    the defaults."""
    ui = ui_preferences(config, load_user_settings()[0])
    return *view_options(ui), editor_option(ui)


def main() -> int:
    args = parse_args()
    config = load_config(CONFIG_FILE)
    languages = load_config(LANGUAGES_FILE)
    if args.list_languages:
        print(format_language_table(languages))
        return 0

    try:
        choose_provider(config, args, require_model=not (args.list_providers or args.list_models))
    except ProviderConfigError as error:
        print(f"Error: {error}")
        return 1
    if args.list_providers:
        print(format_provider_table(config))
        return 0
    if args.list_models:
        if needs_key(current_profile(config)[1]) and not ensure_api_key(config):
            return 1
        try:
            print("\n".join(list_models(config)))
        except ProviderError as error:
            print(f"Error: {error}")
            return 1
        return 0

    if args.file is not None:
        if not args.file.is_file():
            print(f"Error: the file '{args.file}' does not exist.")
            return 1
        source, style = read_text_file(args.file)
        file_label = args.file.name
    else:
        source, style, file_label = SAMPLE_TEXT, FileStyle(), "(sample text)"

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

    def chunker(text: str):
        return chunk_document(text, config["chunking"]["min_words"],
                              config["chunking"]["max_words"])

    document = Document(source, chunker(source))
    provider, profile = current_profile(config)
    model = profile["model"]
    analyzer = None
    if not args.no_analyze:
        if not ensure_api_key(config):
            return 1
        label = args.file.stem if args.file is not None else "sample"
        analyzer = make_analyzer(config, RunLogger(config, label=label))
    line_numbers, summary, editor = choose_view(config)              # D-75, D-76
    EmendatioApp(document, doc_format, file_label, f"{provider}: {model} · {language}",
                 analyzer=analyzer, look=look.name, mode=mode,
                 line_numbers=line_numbers, summary=summary, editor=editor,
                 chunker=chunker,
                 source_path=args.file,         # None for the sample: nothing to save
                 file_style=style,              # saved as it was (D-84, D-87)
                 config=config).run()           # provider can be changed in Settings
    return 0


if __name__ == "__main__":
    sys.exit(main())
