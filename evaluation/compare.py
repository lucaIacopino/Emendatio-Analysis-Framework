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
  dirty (code)  the run was made with uncommitted changes to files that affect the
                results (code, prompts, configuration, samples) -- D-60
  dirty (other) uncommitted changes only to other files (tests, docs, files waiting
                to be moved): the results are those of the commit
  dirty (unknown) an older run log, without the list of changed files
  mixed-start (warm)  the run started with the model already in memory, while others
                in this table started cold: even at temperature 0 the answers can
                differ for this reason only -- D-81
  mixed-version (X)  the run was made with version X of Ollama, others in this table
                with the one of the most recent run -- D-85
  mixed-digest (X)  same model name, but another copy of the model (weights, template,
                parameters) than the most recent run with that name -- D-85
  no-gold       no gold file for this run's sample: no metrics
  unreadable    the run log could not be read

A row without flags is a clean, complete run of one model on the original text.

The column "start" is the state of the model when the run started (D-81): cold (just
loaded, as every experiment starts: D-80), warm (already in memory) or unknown (the
provider does not say it: every OpenAI-compatible service). An unknown state is
shown but is not a flag: nothing says that it is different from the others.
The columns "ollama" (version) and "digest" (the ID of `ollama list`) work in the
same way: unknown for the other providers and for the run logs older than D-85.

Times (D-86): "time_s" is the whole time reported by the provider; "load_s" the part
spent to load the model in the first call; "net_s" = time_s - load_s, the one to use
to compare the speed of runs. Both are empty if the provider does not say load_s.
"""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

from core.chunking import chunk_document
from core.document import Document
from evaluation.gold import GoldError, load_gold
from evaluation.metrics import evaluate, gold_for_run, read_run
from evaluation.runlog import first_load_s, start_state

# Paths whose changes can change the results of a run (D-60).
RESULT_PATHS = ("core/", "llm/", "ui/", "evaluation/", "prompts/", "config/", "scripts/",
                "samples/", "main.py", "requirements.txt")

COLUMNS = ["run", "model", "ollama", "digest", "lang", "chunks_cfg", "prompt", "start",
           "answers", "analyzed", "corrected", "detected", "precision", "recall", "f05",
           "over", "no_change", "leakage", "unanchored", "markup", "time_s", "load_s",
           "net_s", "tokens_in", "tokens_out", "attempts", "flags"]


SEVERAL = " + "              # between the values of a run that has more than one


def _model(record: dict) -> str:
    config = record["config"]["llm"]
    provider = record.get("provider") or config["provider"]
    model = record.get("model") or config.get(provider, {}).get("model", "")
    return f"{provider}:{model}"


def changed_path(line: str) -> str:
    """Path of a `git status --porcelain` line (for renames, the new path)."""
    path = line[3:]
    return path.split(" -> ")[-1].strip('"')


def dirty_kind(records: list[dict]) -> str:
    """'' (clean), 'code', 'other' or 'unknown' (D-60)."""
    changes = None
    for record in records:
        if "git_changes" in record:
            changes = (changes or []) + record["git_changes"]
    if changes is None:                              # older run log
        dirty = any(str(r.get("git_commit", "")).endswith("-dirty") for r in records)
        return "unknown" if dirty else ""
    if not changes:
        return ""
    if any(line == "unknown" or changed_path(line).startswith(RESULT_PATHS)
           for line in changes):
        return "code"
    return "other"


def known_values(records: list[dict], key: str) -> list[str]:
    """The different values of `key` in a run, without the records that do not know it."""
    return sorted({r[key] for r in records if r.get(key, "unknown") != "unknown"})


def answers_fingerprint(records: list[dict], chunk_ids: dict[str, int]) -> str:
    """Short hash of the final answer of every chunk (last record per chunk):
    two runs with the same fingerprint gave exactly the same answers."""
    last = {}
    for record in records:
        chunk_id = chunk_ids.get(record["input"]["target"])
        if chunk_id is not None:
            last[chunk_id] = record.get("result") if record.get("result") is not None \
                else {"error": record.get("error_kind") or "error"}
    digest = hashlib.sha256()
    for chunk_id in sorted(last):
        digest.update(f"{chunk_id}:".encode())
        digest.update(json.dumps(last[chunk_id], sort_keys=True, ensure_ascii=False).encode())
    return digest.hexdigest()[:8]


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
    row["model"] = models[0] if len(models) == 1 else SEVERAL.join(models)
    if len(models) > 1:
        flags.append("mixed-model")
    for column, key, flag in (("ollama", "ollama_version", "mixed-version"),
                              ("digest", "model_digest", "mixed-digest")):
        values = [v.removeprefix("sha256:")[:12] if column == "digest" else v
                  for v in known_values(records, key)]
        row[column] = SEVERAL.join(values) or "unknown"
        if len(values) > 1 and len(models) == 1:         # e.g. updated during the run
            flags.append(flag)
    kind = dirty_kind(records)
    if kind:
        flags.append(f"dirty ({kind})")
    load_s = first_load_s(first)
    row["load_s"] = "" if load_s is None else round(load_s, 2)
    row["start"] = first.get("start_state") or start_state(first)    # older logs: from load_s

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
                                 config["chunking"]["max_words"],
                                 config["document"]["format"])
    original = Document(gold.text, text_chunks)
    by_text = {c.text: c.id for c in text_chunks}
    row["answers"] = answers_fingerprint(records, by_text)
    edited = sum(1 for r in records if r["input"]["target"] in by_text
                 and r["input"]["context"] != original.context_for(by_text[r["input"]["target"]]))
    if edited:
        flags.append(f"edited-ctx ({edited})")

    s, g = report.suggestions, report.gold
    row.update({
        "corrected": f"{g['corrected']}/{g['total']}", "detected": g["detected"],
        "precision": f"{report.precision:.3f}", "recall": f"{report.recall:.3f}",
        "f05": f"{report.f05:.3f}", "over": s["over_correction"],
        "no_change": s["no_change"],
        "leakage": s["context_leakage"], "unanchored": s["unanchored"],
        "markup": s["markup"],
        "time_s": report.timing["total_s"], "tokens_in": report.timing["prompt_tokens"],
        "tokens_out": report.timing["output_tokens"], "attempts": report.timing["attempts"],
    })
    # a chunk analyzed again (in the app) counts with its last answer only: if it is the
    # first one, its loading time is not in time_s and cannot be taken away from it
    first_chunk = first["input"]["target"]
    if row["load_s"] != "" and first_chunk in by_text and \
            sum(r["input"]["target"] == first_chunk for r in records) == 1:
        row["net_s"] = round(row["time_s"] - row["load_s"], 2)
    row["flags"] = ", ".join(flags)
    return row


def add_flag(row: dict, flag: str) -> None:
    row["flags"] = ", ".join(filter(None, [row["flags"], flag]))


def flag_different(rows: list[dict], column: str, flag: str, same=lambda row: "") -> None:
    """Flag the rows whose known value of `column` is not the one of the most recent run
    (a clean one, if there is). `same`: only rows for which it is equal are compared."""
    groups = {}
    for row in rows:
        if row[column] not in ("", "unknown") and SEVERAL not in row[column]:
            groups.setdefault(same(row), []).append(row)
    for group in groups.values():
        newest = max([r for r in group if not r["flags"]] or group, key=lambda r: r["run"])
        for row in group:
            if row[column] != newest[column]:
                add_flag(row, f"{flag} ({row[column]})")


def compare_runs(paths: list[Path], clean_only: bool = False) -> list[dict]:
    """The rows of the table, with the flags that depend on the other rows.
    clean_only: only runs without flags, compared only with each other."""
    rows = [summarize(path) for path in paths]
    if clean_only:
        rows = [r for r in rows if not r["flags"]]
    if any(r["start"] == "cold" for r in rows):
        for row in rows:
            if row["start"] == "warm":
                add_flag(row, "mixed-start (warm)")
    flag_different(rows, "ollama", "mixed-version")
    flag_different(rows, "digest", "mixed-digest", same=lambda row: row["model"])
    if clean_only:
        rows = [r for r in rows if not r["flags"]]
    return rows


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
    rows = compare_runs(sorted(args.runs), args.clean_only)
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
