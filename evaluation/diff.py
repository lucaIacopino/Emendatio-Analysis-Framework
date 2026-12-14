"""What exactly differs between two runs, chunk by chunk (D-61).

    python -m evaluation.diff runs/RUN_A.jsonl runs/RUN_B.jsonl

For each chunk analyzed in both runs (last record per chunk), says whether
the answers are identical and, if not, which suggestions differ and in which
fields (original, replacement, category, severity, explanation), word by
word for the texts. Used to explain runs that should be identical (same
model, temperature 0, fixed seed) but have different answer fingerprints.
"""

import argparse
import difflib
import sys
from pathlib import Path

from evaluation.metrics import read_run

FIELDS = ("original", "replacement", "category", "severity", "explanation")


def last_answers(records: list[dict]) -> dict[str, dict]:
    """target text -> final answer (result, or the error) of that chunk."""
    answers = {}
    for record in records:
        result = record.get("result")
        answers[record["input"]["target"]] = (
            result if result is not None else {"error": record.get("error") or "error"})
    return answers


def word_diff(a: str, b: str) -> str:
    """'common [-removed-] {+added+} common' on words."""
    wa, wb = a.split(), b.split()
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=wa, b=wb).get_opcodes():
        if op == "equal":
            out.append(" ".join(wa[i1:i2]))
        if op in ("delete", "replace"):
            out.append("[-" + " ".join(wa[i1:i2]) + "-]")
        if op in ("insert", "replace"):
            out.append("{+" + " ".join(wb[j1:j2]) + "+}")
    return " ".join(out)


def compare_answers(a: dict, b: dict) -> list[str]:
    """Differences between two answers of the same chunk (empty list = identical)."""
    if a == b:
        return []
    if "error" in a or "error" in b:
        return [f"A: {a.get('error', 'answer')} | B: {b.get('error', 'answer')}"]
    lines = []
    if a.get("has_errors") != b.get("has_errors"):
        lines.append(f"has_errors: {a.get('has_errors')} -> {b.get('has_errors')}")
    sa, sb = a.get("suggestions", []), b.get("suggestions", [])
    if len(sa) != len(sb):
        lines.append(f"number of suggestions: {len(sa)} -> {len(sb)}")
    for n, (x, y) in enumerate(zip(sa, sb), start=1):
        for name in FIELDS:
            if x.get(name) != y.get(name):
                lines.append(f"suggestion {n} {name}: {word_diff(str(x.get(name)), str(y.get(name)))}")
    for n, extra in enumerate(sa[len(sb):], start=len(sb) + 1):
        lines.append(f"suggestion {n} only in A: {extra.get('original')!r} -> {extra.get('replacement')!r}")
    for n, extra in enumerate(sb[len(sa):], start=len(sa) + 1):
        lines.append(f"suggestion {n} only in B: {extra.get('original')!r} -> {extra.get('replacement')!r}")
    return lines


def diff_runs(records_a: list[dict], records_b: list[dict]) -> list[str]:
    a, b = last_answers(records_a), last_answers(records_b)
    order = list(dict.fromkeys(r["input"]["target"] for r in records_a + records_b))
    lines, same = [], 0
    for n, target in enumerate(order, start=1):
        label = f"chunk {n} ({target[:50]!r}...)"
        if target not in a or target not in b:
            lines.append(f"{label}: only in {'A' if target in a else 'B'}")
            continue
        differences = compare_answers(a[target], b[target])
        if not differences:
            same += 1
            continue
        lines.append(f"{label}:")
        lines += [f"    {d}" for d in differences]
    lines.append(f"{same} of {len(order)} chunks identical")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="What differs between two runs.")
    parser.add_argument("run_a", type=Path)
    parser.add_argument("run_b", type=Path)
    args = parser.parse_args()
    try:
        lines = diff_runs(read_run(args.run_a), read_run(args.run_b))
    except (OSError, ValueError, KeyError) as error:
        print(f"Error: {error}")
        return 1
    print(f"A: {args.run_a.name}\nB: {args.run_b.name}")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
