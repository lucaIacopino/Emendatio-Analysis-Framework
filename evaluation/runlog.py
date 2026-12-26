"""Experiment logging (see D-22).

One JSON object per analyzed chunk, one line each (JSON Lines), in a file
under runs/. Every record is self-contained: it says which code, prompt,
model and settings produced it, what was sent, what came back (every
attempt, raw), the validated result and where each suggestion was
anchored. The thesis metrics are computed later from these files only.
"""

import dataclasses
import hashlib
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from core.anchor import Anchor
from llm.analyze import Analysis, AnalysisError, model_identity

REPO_DIR = Path(__file__).resolve().parent.parent
RUNS_DIR = REPO_DIR / "runs"
# A first call that loads the model for at least this long is a cold start (D-81).
# Measured with qwen3.5:9b: more than 6 s when it is loaded, less than 0.01 s when it is not.
COLD_START_S = 1.0
PROMPT_FILES = ["system.txt", "user.txt", "formats.toml"]
EXTRA_RULES = re.compile(r"^extra_rules = '''.*?^'''\n", re.M | re.S)


def git_commit() -> str:
    """Current commit of the repository (+ '-dirty' if there are local changes)."""
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_DIR,
                                capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain"], cwd=REPO_DIR,
                               capture_output=True, text=True, check=True).stdout.strip()
        return commit + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def git_changes() -> list[str]:
    """Files that differ from the commit, as `git status --porcelain` lines
    (" M llm/analyze.py", "?? docs_thesis_log.md", ...), every untracked file
    listed: with them "-dirty" can be judged (code changed, or only other files)."""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                             cwd=REPO_DIR, capture_output=True, text=True, check=True).stdout
        return [line for line in out.splitlines() if line.strip()]
    except (OSError, subprocess.CalledProcessError):
        return ["unknown"]


def prompt_fingerprint(doc_format: str) -> str:
    """Short hash of the prompt files: changes whenever any prompt text changes.

    The `extra_rules` of the other formats are left out (D-92): the model never sees
    them, and with them a new rule for LaTeX would make the runs on Markdown look as
    if they had been made with another prompt."""
    digest = hashlib.sha256()
    for name in PROMPT_FILES:
        text = (REPO_DIR / "prompts" / name).read_text(encoding="utf-8")
        if name == "formats.toml":
            tables = re.split(r"(?m)^(?=\[)", text)
            text = "".join(table if table.startswith(f"[{doc_format}]") else
                           EXTRA_RULES.sub("", table) for table in tables)
        digest.update(text.encode("utf-8"))
    return digest.hexdigest()[:12]


def anchor_record(index: int, anchor: Anchor) -> dict:
    """Anchoring outcome of the suggestion at position `index` of the result, and why it
    was discarded, if it was (D-91)."""
    record = {"suggestion": index, "outcome": anchor.outcome,
              "start": anchor.start, "end": anchor.end, "score": round(anchor.score, 4)}
    return record | ({"discarded": anchor.discarded} if anchor.discarded else {})


def first_load_s(record: dict) -> float | None:
    """Loading time of the model in the first call of a record; None if not said."""
    attempts = record.get("attempts") or [{}]
    return (attempts[0].get("metrics") or {}).get("load_s")


def start_state(record: dict) -> str:
    """State of the model when a run started, from its first record: "cold" (the first
    call had to load it), "warm" (it was already in memory) or "unknown" (the provider
    does not say how long the loading took, or the call had no answer): D-81."""
    load_s = first_load_s(record)
    if load_s is None:
        return "unknown"
    return "cold" if load_s >= COLD_START_S else "warm"


class RunLogger:
    """Appends one record per analyzed chunk to runs/<timestamp>_<label>.jsonl."""

    def __init__(self, config: dict, label: str = "run", runs_dir: Path = RUNS_DIR):
        started = datetime.now()
        runs_dir.mkdir(parents=True, exist_ok=True)
        self.path = runs_dir / f"{started:%Y-%m-%d_%H%M%S}_{label}.jsonl"
        n = 2
        while self.path.exists():        # another run started in the same second:
            self.path = runs_dir / f"{started:%Y-%m-%d_%H%M%S}_{label}_{n}.jsonl"   # never append to it
            n += 1
        self.start_state: str | None = None          # known after the first call
        self.identities: dict[str, dict] = {}        # per provider profile (D-85)
        # Same for every record of this run: computed once.
        self.header = {
            "run": self.path.stem,
            "git_commit": git_commit(),
            "git_changes": git_changes(),    # what "-dirty" means for this run (D-60)
            "prompt_version": config["prompt"]["version"],
            "prompt_hash": prompt_fingerprint(config["document"]["format"]),
            "config": config,          # contains no secrets by design (D-21)
        }

    def identity(self, answered: bool) -> dict[str, str]:
        """Version of Ollama and digest of the model in use (D-85). Asked only after an
        answer (the server is there, and does not keep the user waiting), and again only
        if it could not say; per profile, because Settings can change it during a run."""
        config = self.header["config"]
        name = config["llm"]["provider"]
        key = json.dumps([name, config["llm"].get(name)], sort_keys=True, default=str)
        known = self.identities.get(key, {"ollama_version": "unknown", "model_digest": "unknown"})
        if answered and "unknown" in known.values():
            known = self.identities[key] = model_identity(config)
        return known

    def log(self, context: str, target: str, analysis: Analysis | None = None,
            anchors: list[Anchor] | None = None, error: AnalysisError | None = None,
            case: str = "") -> None:
        """Write the record of one chunk: pass `analysis` (+ `anchors`) or `error`."""
        source = analysis if analysis is not None else error
        record = {
            **self.header,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            # which model answered: explicit, because it can change during a run (D-55)
            "provider": self.header["config"]["llm"]["provider"],
            "model": self.header["config"]["llm"][self.header["config"]["llm"]["provider"]].get("model"),
            **self.identity(answered=bool(source and source.replies)),
            "case": case,
            "input": {"context": context, "target": target},
            "attempts": [dataclasses.asdict(r) for r in (source.replies if source else [])],
            "problems": source.problems if source else [],
            "result": analysis.result.model_dump() if analysis else None,
            "anchors": [anchor_record(i, a) for i, a in enumerate(anchors or [])],
            "error": str(error) if error else None,
            # why it failed, for the failure statistics (D-50): "no_usable_answer" or
            # the ProviderError kind ("unreachable", "model_missing", "timeout", "other")
            "error_kind": getattr(error, "kind", "no_usable_answer") if error else None,
        }
        if self.start_state is None:
            self.start_state = start_state(record)
        record["start_state"] = self.start_state
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
