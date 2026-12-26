"""Metrics of a run against the gold standard of its sample (D-57, D-58).

    python -m evaluation.metrics runs/2026-12-09_173045_long_sample.jsonl
    python -m evaluation.metrics RUN.jsonl --gold samples/long_sample.gold.toml --json

How a run is compared with the gold (rule agreed with Luca, D-58):
- each run-log record is placed in the text by its target chunk (chunks are
  verbatim slices of the text); if a chunk was analyzed more than once
  (re-analysis), its last record counts;
- the suggestions are loaded into the app's own document model, so each one
  becomes exactly the edit the app would apply (core/document.py);
- a gold error is CORRECTED if a suggestion, applied alone, gives the same
  text as one of its expected corrections applied alone (deleting either
  "the" of "the the" is correct); DETECTED if a suggestion touches it but
  gives another text; MISSED otherwise;
- a suggestion that corrects an error is CORRECT, one that touches an error
  but gets it wrong is WRONG, one that touches no error is an OVER-CORRECTION;
- a suggestion that, applied, leaves the text as it is (the proposed text is the
  one already there) is NO CHANGE, wherever it is: it detects nothing and
  corrects nothing, but the user would have to read it (D-82);
  a suggestion that could not be anchored is CONTEXT LEAKAGE if its quote is
  in the context (the previous chunk), otherwise UNANCHORED;
- a suggestion DISCARDED by the application because it would change the markup
  (D-91) is counted apart: the user never sees it, so it is not in the precision;
- precision = correct / anchored suggestions (NO CHANGE included); recall = corrected / gold errors;
  F0.5 weights precision more (a corrector that invents errors is worse than
  one that misses some), as usual in grammatical error correction.
"""

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from core.anchor import Anchor
from core.chunking import chunk_document
from core.document import Document, Edit
from core.spaces import on_one_line
from evaluation.gold import Gold, GoldError, InsertedError, load_gold
from llm.schema import AnalysisResult, Suggestion

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"


def read_run(path: str | Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines()
            if line.strip()]


def gold_for_run(path: str | Path) -> Path:
    """runs/<date>_<time>_<label>[_<n>].jsonl -> samples/<label>.gold.toml

    The full label is tried first (a sample may be called e.g. "text_2"); only if
    that gold does not exist, a trailing "_<n>" (two runs started in the same
    second, D-60) is removed.
    """
    label = re.sub(r"^\d{4}-\d{2}-\d{2}_\d{6}_", "", Path(path).stem)
    full = SAMPLES_DIR / f"{label}.gold.toml"
    if full.exists():
        return full
    base = re.sub(r"_\d+$", "", label)
    return SAMPLES_DIR / f"{base}.gold.toml"


def f_beta(precision: float, recall: float, beta: float = 0.5) -> float:
    if precision == 0 and recall == 0:
        return 0.0
    b2 = beta * beta
    return (1 + b2) * precision * recall / (b2 * precision + recall)


def _apply(text: str, start: int, end: int, replacement: str) -> str:
    return text[:start] + replacement + text[end:]


def _near(edit: Edit, error: InsertedError) -> bool:
    """The suggestion changes the error's words or touches them (adjacent counts)."""
    return edit.start <= error.end and error.start <= edit.end


@dataclass
class Report:
    run: str
    provider: str
    model: str
    prompt_version: str
    chunks: dict = field(default_factory=dict)
    suggestions: dict = field(default_factory=dict)
    gold: dict = field(default_factory=dict)
    precision: float = 0.0
    recall: float = 0.0
    f05: float = 0.0
    by_category: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)          # one line per gold error
    others: list = field(default_factory=list)          # over-corrections, no change, ...
    timing: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def evaluate(records: list[dict], gold: Gold, run_name: str = "") -> Report:
    if not records:
        raise ValueError("empty run log")
    config = records[0]["config"]
    provider = records[0].get("provider") or config["llm"]["provider"]
    model = records[0].get("model") or config["llm"][provider].get("model", "")
    report = Report(run=run_name, provider=provider, model=model,
                    prompt_version=records[0].get("prompt_version", ""))

    chunks = chunk_document(gold.text, config["chunking"]["min_words"],
                            config["chunking"]["max_words"], config["document"]["format"])
    by_text = {c.text: c.id for c in chunks}
    last: dict[int, dict] = {}
    unmatched = 0
    for record in records:                       # file order: a re-analysis comes later
        chunk_id = by_text.get(record["input"]["target"])
        if chunk_id is None:
            unmatched += 1
            continue
        last[chunk_id] = record
    if unmatched:
        report.warnings.append(f"{unmatched} record(s) whose target is not a chunk of "
                               f"{gold.source_path.name} (other text or chunk size)")

    document = Document(gold.text, chunks, config["document"]["format"])
    failed_chunks = []
    counts = Counter()
    for chunk_id, record in sorted(last.items()):
        if record.get("result") is None:
            failed_chunks.append(chunk_id)
            continue
        result = AnalysisResult(**record["result"])
        for a in record["anchors"]:
            if a.get("discarded"):
                counts["total"] += 1
                counts["markup"] += 1
                sug = result.suggestions[a["suggestion"]]
                report.others.append({"kind": "markup", "original": sug.original,
                                      "replacement": sug.replacement, "category": sug.category,
                                      "reason": a["discarded"]})
        anchors = [Anchor(suggestion=result.suggestions[a["suggestion"]], outcome=a["outcome"],
                          start=a["start"], end=a["end"], score=a["score"])
                   for a in record["anchors"] if not a.get("discarded")]
        result.suggestions = [a.suggestion for a in anchors]
        document.set_analysis(chunk_id, result, anchors, record["input"]["context"])

    text = gold.text
    targets = {e.id: {_apply(text, e.start, e.end, x) for x in e.expected} for e in gold.errors}
    corrected, detected = {}, {}
    for sid, item in sorted(document.suggestions.items()):
        sug = item.suggestion
        counts["total"] += 1
        edit = document.edit_of(sid)
        if edit is None:
            context = last[item.chunk_id]["input"]["context"]
            kind = "context_leakage" if context and sug.original in context else "unanchored"
            counts[kind] += 1
            report.others.append({"kind": kind, "original": sug.original,
                                  "replacement": sug.replacement, "category": sug.category})
            continue
        counts["anchored"] += 1
        applied = _apply(text, edit.start, edit.end, edit.text)
        hit = next((e for e in gold.errors if applied in targets[e.id]), None)
        if hit is not None:
            counts["correct"] += 1
            corrected.setdefault(hit.id, sug)
            continue
        if applied == text:
            counts["no_change"] += 1
            report.others.append({"kind": "no_change", "original": sug.original,
                                  "replacement": sug.replacement, "category": sug.category,
                                  "explanation": sug.explanation})
            continue
        near = next((e for e in gold.errors if _near(edit, e)), None)
        if near is not None:
            counts["wrong"] += 1
            detected.setdefault(near.id, sug)
            continue
        counts["over_correction"] += 1
        report.others.append({"kind": "over_correction", "original": sug.original,
                              "replacement": sug.replacement, "category": sug.category,
                              "explanation": sug.explanation})

    in_failed = {e.id for e in gold.errors
                 if any(chunks[c].start <= e.start < chunks[c].end for c in failed_chunks)}
    category = defaultdict(Counter)
    for error in gold.errors:
        if error.id in corrected:
            status, sug = "corrected", corrected[error.id]
        elif error.id in detected:
            status, sug = "detected", detected[error.id]
        else:
            status, sug = ("missed (chunk failed)" if error.id in in_failed else "missed"), None
        category[error.category]["total"] += 1
        category[error.category][status.split(" ")[0]] += 1
        report.errors.append({"id": error.id, "fragment": error.fragment,
                              "category": error.category, "status": status,
                              "suggestion": on_one_line(f"{sug.original} -> {sug.replacement}")
                              if sug else ""})

    text_chunks = [c for c in chunks if c.kind == "text"]
    report.chunks = {"text": len(text_chunks), "analyzed": len(last) - len(failed_chunks),
                     "failed": len(failed_chunks),
                     "not_analyzed": len(text_chunks) - len(last)}
    report.suggestions = {k: counts[k] for k in ("total", "anchored", "correct", "wrong",
                                                 "over_correction", "no_change",
                                                 "context_leakage", "unanchored", "markup")}
    report.gold = {"total": len(gold.errors), "corrected": len(corrected),
                   "detected": len(detected), "missed": len(gold.errors) - len(corrected)
                   - len(detected), "in_failed_chunks": len(in_failed)}
    report.precision = counts["correct"] / counts["anchored"] if counts["anchored"] else 0.0
    report.recall = len(corrected) / len(gold.errors) if gold.errors else 0.0
    report.f05 = f_beta(report.precision, report.recall)
    report.by_category = {c: dict(v) for c, v in sorted(category.items())}

    attempts = [a for r in last.values() for a in r.get("attempts", [])]
    report.timing = {
        "total_s": round(sum((a.get("metrics") or {}).get("total_s") or 0 for a in attempts), 2),
        "prompt_tokens": sum((a.get("metrics") or {}).get("prompt_tokens") or 0 for a in attempts),
        "output_tokens": sum((a.get("metrics") or {}).get("output_tokens") or 0 for a in attempts),
        "attempts": len(attempts), "records": len(records), "chunks_reanalyzed":
            len(records) - unmatched - len(last)}
    return report


def format_report(report: Report) -> str:
    s, g = report.suggestions, report.gold
    lines = [f"run: {report.run}",
             f"model: {report.provider}: {report.model} | prompt {report.prompt_version}",
             f"chunks: {report.chunks['analyzed']}/{report.chunks['text']} analyzed, "
             f"{report.chunks['failed']} failed, {report.chunks['not_analyzed']} not analyzed",
             "",
             f"GOLD ERRORS  corrected {g['corrected']}/{g['total']} | detected but wrong "
             f"{g['detected']} | missed {g['missed']}"
             + (f" ({g['in_failed_chunks']} in failed chunks)" if g["in_failed_chunks"] else ""),
             f"SUGGESTIONS  {s['total']} total | {s['anchored']} anchored: {s['correct']} correct, "
             f"{s['wrong']} wrong, {s['over_correction']} over-corrections, "
             f"{s['no_change']} no change | "
             f"{s['context_leakage']} context leakage, {s['unanchored']} unanchored, "
             f"{s['markup']} discarded (markup)",
             f"precision {report.precision:.3f} | recall {report.recall:.3f} | "
             f"F0.5 {report.f05:.3f}",
             f"time {report.timing['total_s']} s | tokens in {report.timing['prompt_tokens']} "
             f"out {report.timing['output_tokens']} | attempts {report.timing['attempts']}",
             "", "by category:"]
    for name, c in report.by_category.items():
        lines.append(f"  {name:<24} {c.get('corrected', 0)}/{c['total']} corrected"
                     + (f", {c['detected']} wrong" if c.get("detected") else "")
                     + (f", {c['missed']} missed" if c.get("missed") else ""))
    lines += ["", "per error:"]
    for e in report.errors:
        lines.append(f"  #{e['id']:<3}{e['status']:<22}{e['fragment'][:40]:<42}{e['suggestion']}")
    if report.others:
        lines += ["", "other suggestions:"]
        for o in report.others:
            lines.append(f"  {o['kind']:<16}{o['original'][:45]!r} -> {o['replacement'][:45]!r}"
                         + (f" ({o['reason']})" if o["kind"] == "markup" else ""))
    for warning in report.warnings:
        lines.append(f"warning: {warning}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Metrics of a run against its gold standard.")
    parser.add_argument("run", type=Path, help="run log (runs/*.jsonl)")
    parser.add_argument("--gold", type=Path, help="gold file (default: from the run's label)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args()
    gold_path = args.gold or gold_for_run(args.run)
    try:
        gold = load_gold(gold_path)
        report = evaluate(read_run(args.run), gold, args.run.name)
    except (GoldError, OSError, ValueError) as error:
        print(f"Error: {error}")
        return 1
    print(json.dumps(report.as_dict(), indent=2, ensure_ascii=False) if args.json
          else format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
