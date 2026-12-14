"""Comparison table of many runs (D-59).

    python -m evaluation.compare runs/*long_sample.jsonl
    python -m evaluation.compare runs/*.jsonl --csv results/table.csv

One row per run: model, settings, metrics (D-58), time, tokens, and FLAGS
that say when a row must not be compared with the others as it is:

  partial       not every text chunk has a usable analysis (closed early, failures)
  edited-ctx    some chunk got a context changed by the user's decisions (UI runs):
                fine for real use, not for an experiment (context must be the
                original text to compare runs)
  mixed-model   provider or model changed during the run (Settings)
  text-differs  records whose chunk is not in the current sample text (the text
                or the chunk sizes were different): those records are ignored
  dirty         the run was made with uncommitted changes in the repository
                (also untracked files: code may or may not have differed)
  no-gold       no gold file for this run's sample: no metrics
  unreadable    the run log could not be read

A row without flags is a clean, complete run of one model on the original text.
"""

import argparse
import csv
import sys
from pathlib import Path

from core.chunking import chunk_document
from core.document import Document
from evaluation.gold import GoldError, load_gold
from evaluation.metrics import evaluate, gold_for_run, read_run

COLUMNS = ["run", "model", "lang", "chunks_cfg", "prompt", "analyzed", "corrected",
           "detected", "precision", "recall", "f05", "over", "leakage", "unanchored",
           "time_s", "tokens_in", "tokens_out", "attempts", "flags"]


def _model(record: dict) -> str:
    config = record["config"]["llm"]
    provider = record.get("provider") or config["provider"]
    model = record.get("model") or config.get(provider, {}).get("model", "")
    return f"{provider}:{model}"


def summarize(path: Path) -> dict:
    """One row of the table for one run log; never raises."""
    row = {column: "" for column in COLUMNS}
    row["run"] = path.stem
    flags = []
    try:
        records = read_run(path)
        if not records:
            raise ValueError("empty")
    except (OSError, ValueError) as error:
        row["flags"] = f"unreadable ({error})"
        return row
    first = records[0]
    config = first["config"]
    row["lang"] = config["document"]["language"]
    row["chunks_cfg"] = f"{config['chunking']['min_words']}-{config['chunking']['max_words']}"
    row["prompt"] = f"{first.get('prompt_version', '')}/{first.get('prompt_hash', '')[:6]}"
    models = sorted({_model(r) for r in records})
    row["model"] = models[0] if len(models) == 1 else " + ".join(models)
    if len(models) > 1:
        flags.append("mixed-model")
    if any(str(r.get("git_commit", "")).endswith("-dirty") for r in records):
        flags.append("dirty")

    try:
        gold = load_gold(gold_for_run(path))
    except GoldError as error:
        row["flags"] = ", ".join(flags + [f"no-gold ({error})"])
        return row
    try:
        report = evaluate(records, gold, path.name)
    except (KeyError, TypeError, ValueError, IndexError) as error:
        row["flags"] = ", ".join(flags + [f"unreadable ({type(error).__name__}: {error})"])
        return row

    chunks = report.chunks
    row["analyzed"] = f"{chunks['analyzed']}/{chunks['text']}"
    if chunks["analyzed"] < chunks["text"]:
        flags.append("partial")
    if report.warnings:
        flags.append("text-differs")

    # contexts: compare each record's context with the original previous chunk
    text_chunks = chunk_document(gold.text, config["chunking"]["min_words"],
                                 config["chunking"]["max_words"])
    original = Document(gold.text, text_chunks)
    by_text = {c.text: c.id for c in text_chunks}
    edited = sum(1 for r in records if r["input"]["target"] in by_text
                 and r["input"]["context"] != original.context_for(by_text[r["input"]["target"]]))
    if edited:
        flags.append(f"edited-ctx ({edited})")

    s, g = report.suggestions, report.gold
    row.update({
        "corrected": f"{g['corrected']}/{g['total']}", "detected": g["detected"],
        "precision": f"{report.precision:.3f}", "recall": f"{report.recall:.3f}",
        "f05": f"{report.f05:.3f}", "over": s["over_correction"],
        "leakage": s["context_leakage"], "unanchored": s["unanchored"],
        "time_s": report.timing["total_s"], "tokens_in": report.timing["prompt_tokens"],
        "tokens_out": report.timing["output_tokens"], "attempts": report.timing["attempts"],
    })
    row["flags"] = ", ".join(flags)
    return row


def format_table(rows: list[dict]) -> str:
    shown = [c for c in COLUMNS if c != "flags"]
    widths = {c: max(len(c), *(len(str(r[c])) for r in rows)) for c in shown}
    lines = ["  ".join(c.ljust(widths[c]) for c in shown) + "  flags"]
    for r in rows:
        lines.append("  ".join(str(r[c]).ljust(widths[c]) for c in shown) + "  " + r["flags"])
    clean = sum(1 for r in rows if not r["flags"])
    lines.append(f"\n{len(rows)} runs, {clean} clean (no flags). "
                 "Flags: see python -m evaluation.compare --help")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Comparison table of runs against their gold standard.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("runs", nargs="+", type=Path, help="run logs (runs/*.jsonl)")
    parser.add_argument("--csv", type=Path, help="also write the table as CSV")
    parser.add_argument("--clean-only", action="store_true", help="only runs without flags")
    args = parser.parse_args()
    rows = [summarize(path) for path in sorted(args.runs)]
    if args.clean_only:
        rows = [r for r in rows if not r["flags"]]
    if not rows:
        print("No runs to show.")
        return 1
    print(format_table(rows))
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerows(rows)
        print(f"CSV written to {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
