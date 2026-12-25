"""Run experiments without the interface (D-62).

    python -m evaluation.run_experiment samples/long_sample.md --repeat 3
    python -m evaluation.run_experiment samples/long_sample.md --repeat 3 --lang en_GB
    python -m evaluation.run_experiment samples/long_sample.md --provider ollama-openai \\
        --min-words 80 --max-words 300

Every repetition analyses every text chunk in order, with the ORIGINAL
previous chunk as context (no decisions, unlike the app), and writes a normal
run log (case "experiment"). At the end it prints the comparison table of
the runs just made (D-59), with the number of distinct answer fingerprints
(D-60, method rule: reproducibility is measured in every experiment).

Before the measured runs the model is warmed up with one call that is not
logged (D-80): a model that has just been loaded can answer differently from
one already in memory, even at temperature 0. --no-warm-up skips it (to
measure a cold start, or to save a call to a paid service).

Settings come ONLY from config/default.toml and the command line (plus the
user's own provider profiles): the user's Settings of the app are ignored,
so the same command means the same experiment on every computer.

Refuses to start if files that can change the results are not committed
(dirty "code", D-60): every run must be traceable to one commit. --allow-dirty
forces it; those runs stay flagged in the table.
"""

import argparse
import sys
import time
from pathlib import Path

from core.anchor import anchor_suggestions
from core.chunking import chunk_document
from core.document import Document
from core.options import OptionError, resolve_format, resolve_language
from evaluation.compare import dirty_kind, format_table, summarize
from evaluation.runlog import RunLogger, git_changes
from llm.analyze import AnalysisError, ProviderError, analyze
from llm.config import load_config
from llm.providers import ProviderConfigError, current_profile, load_user_profiles, select_provider
from main import ensure_api_key

REPO_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = REPO_DIR / "config" / "default.toml"
FORMATS_FILE = REPO_DIR / "prompts" / "formats.toml"
LANGUAGES_FILE = REPO_DIR / "prompts" / "languages.toml"


def parse_args(argv=None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run experiments on a sample without the interface.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("file", type=Path, help="sample text (e.g. samples/long_sample.md)")
    parser.add_argument("--repeat", type=int, default=1, help="number of runs (default 1)")
    parser.add_argument("--provider", help="provider profile (default: config/default.toml)")
    parser.add_argument("--model", help="model name for the provider")
    parser.add_argument("--lang", help="language of the text (code or name)")
    parser.add_argument("--format", help="document format (default: from the extension)")
    parser.add_argument("--min-words", type=int, help="chunking: minimum words (D-26)")
    parser.add_argument("--max-words", type=int, help="chunking: maximum words (D-26)")
    parser.add_argument("--no-warm-up", dest="warm_up", action="store_false",
                        help="do not call the model once, unlogged, before the runs")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="run even with uncommitted changes to code/prompts/config")
    parser.add_argument("--runs-dir", type=Path, default=REPO_DIR / "runs",
                        help=argparse.SUPPRESS)          # tests write elsewhere
    return parser.parse_args(argv)


def prepare_config(args: argparse.Namespace) -> dict:
    """The configuration of the experiment; raises OptionError / ProviderConfigError."""
    config = load_config(CONFIG_FILE)
    warning = load_user_profiles(config)
    if warning:
        print(f"Warning: {warning}")
    select_provider(config, args.provider, args.model)
    supported = list(load_config(FORMATS_FILE))
    config["document"]["format"] = resolve_format(args.file, args.format, supported,
                                                  fallback="md")
    language, warning = resolve_language(args.lang, config["document"]["language"],
                                         load_config(LANGUAGES_FILE))
    if warning:
        print(f"Warning: {warning}")
    config["document"]["language"] = language
    if args.min_words is not None:
        config["chunking"]["min_words"] = args.min_words
    if args.max_words is not None:
        config["chunking"]["max_words"] = args.max_words
    if config["chunking"]["min_words"] > config["chunking"]["max_words"]:
        raise OptionError("--min-words cannot be larger than --max-words")
    if args.repeat < 1:
        raise OptionError("--repeat must be at least 1")
    return config


def warm_up(config: dict, text: str) -> bool:
    """Call the model once, without logging it, so that every run starts with the
    model in memory (D-80). Returns False if the model did not answer; a problem
    that would make every chunk fail is raised (ProviderError).

    The text is the LAST chunk, with its context: the first run then starts in the
    state in which the following ones start, right after the end of another run.
    """
    chunks = chunk_document(text, config["chunking"]["min_words"],
                            config["chunking"]["max_words"])
    text_chunks = [c for c in chunks if c.kind == "text"]
    if not text_chunks:
        return False
    last = text_chunks[-1]
    started = time.monotonic()
    try:
        analyze(config, Document(text, chunks).context_for(last.id), last.text)
    except ProviderError as error:
        if error.stops_queue:
            raise
        print(f"  warm-up failed ({error}): the runs start without it")
        return False
    except AnalysisError:
        pass                            # not a usable answer, but the model has worked
    print(f"  warm-up (not logged): {time.monotonic() - started:.1f} s", flush=True)
    return True


def run_once(config: dict, text: str, label: str, runs_dir: Path,
             number: int, total: int, warmed_up: bool) -> tuple[Path, bool]:
    """One complete run. Returns (run log, completed); completed is False if a
    problem that would make every chunk fail stopped it."""
    chunks = chunk_document(text, config["chunking"]["min_words"],
                            config["chunking"]["max_words"])
    document = Document(text, chunks)                  # pristine: original contexts
    logger = RunLogger(config, label=label, runs_dir=runs_dir, warm_up=warmed_up)
    text_chunks = [c for c in chunks if c.kind == "text"]
    threshold = config["anchoring"]["fuzzy_threshold"]
    for n, chunk in enumerate(text_chunks, start=1):
        context = document.context_for(chunk.id)
        started = time.monotonic()
        try:
            analysis = analyze(config, context, chunk.text)
        except ProviderError as error:
            logger.log(context, chunk.text, error=error, case="experiment")
            if error.stops_queue:
                print(f"  run {number}/{total}: STOPPED at chunk {n}: {error}")
                return logger.path, False
            print(f"  run {number}/{total} chunk {n}/{len(text_chunks)}: failed ({error})")
            continue
        except AnalysisError as error:
            logger.log(context, chunk.text, error=error, case="experiment")
            print(f"  run {number}/{total} chunk {n}/{len(text_chunks)}: failed ({error})")
            continue
        anchors = anchor_suggestions(chunk.text, analysis.result.suggestions, threshold)
        logger.log(context, chunk.text, analysis=analysis, anchors=anchors, case="experiment")
        print(f"  run {number}/{total} chunk {n}/{len(text_chunks)}: "
              f"{len(analysis.result.suggestions)} suggestions, "
              f"{time.monotonic() - started:.1f} s", flush=True)
    return logger.path, True


def main(argv=None) -> int:
    args = parse_args(argv)
    if not args.file.is_file():
        print(f"Error: the file '{args.file}' does not exist.")
        return 1
    try:
        config = prepare_config(args)
    except (OptionError, ProviderConfigError) as error:
        print(f"Error: {error}")
        return 1

    kind = dirty_kind([{"git_commit": "-dirty", "git_changes": git_changes()}])
    if kind == "code" and not args.allow_dirty:
        print("Error: files that can change the results are not committed "
              "(git status). Commit them, or use --allow-dirty (the runs stay flagged).")
        return 1

    name, profile = current_profile(config)
    if not ensure_api_key(config):                      # same key handling as the app
        return 1
    print(f"Experiment: {args.file.name} | {name}: {profile['model']} | "
          f"{config['document']['language']} | chunks "
          f"{config['chunking']['min_words']}-{config['chunking']['max_words']} | "
          f"{args.repeat} run(s)")

    text = args.file.read_text(encoding="utf-8")
    try:
        warmed_up = args.warm_up and warm_up(config, text)
    except ProviderError as error:
        print(f"  STOPPED at the warm-up: {error}")
        return 1
    paths, stopped = [], False
    for number in range(1, args.repeat + 1):
        path, completed = run_once(config, text, args.file.stem, args.runs_dir,
                                   number, args.repeat, warmed_up)
        paths.append(path)
        if not completed:
            stopped = True
            break

    rows = [summarize(path) for path in paths]
    print()
    print(format_table(rows))
    distinct = {r["answers"] for r in rows if r["answers"]}
    print(f"distinct answer fingerprints: {len(distinct)} over {len(rows)} run(s)")
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
