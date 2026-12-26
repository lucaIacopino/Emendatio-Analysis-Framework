"""D-92: a rule added for LaTeX must not change what is sent for the other formats."""

import copy
import hashlib

import pytest

import evaluation.runlog as runlog
from evaluation.runlog import prompt_fingerprint
from llm.config import load_config
from llm.prompt import build_messages

CONFIG = load_config("config/default.toml")


def prompt_for(doc_format):
    config = copy.deepcopy(CONFIG)
    config["document"].update(format=doc_format, language="English")
    system, user = build_messages(config, "The context.", "The target.")
    return system["content"], user["content"]


@pytest.mark.parametrize("doc_format, sent", [
    ("md", "d28d6970a5e9"), ("txt", "f366cd9a7810")])
def test_the_prompt_of_the_recorded_runs_has_not_changed(doc_format, sent):
    """Text and hash of prompt v0.4 as in the run logs from 9 to 26 December. If this fails
    the prompt has changed: it needs a new version, and those runs are not comparable."""
    text = "\0".join(prompt_for(doc_format))
    assert hashlib.sha256(text.encode()).hexdigest()[:12] == sent
    assert prompt_fingerprint(doc_format) == "66d6b5f59165"


def test_latex_has_its_own_rules_and_hash():
    system, _ = prompt_for("tex")
    assert "\\caption" in system and "``...''" in system and "{format_rules}" not in system
    assert "begin or end in the middle of a sentence. This is not an error.\n\nWHAT" in system
    assert all("\\caption" not in prompt_for(other)[0] for other in ("md", "txt"))
    assert prompt_fingerprint("tex") != prompt_fingerprint("md")


@pytest.mark.parametrize("name, old, new, changed", [
    ("formats.toml", "Labels, citation keys", "Labels, keys", {"tex"}),
    ("formats.toml", "Leave Markdown syntax", "Keep Markdown syntax", {"md", "txt", "tex"}),
    ("system.txt", "careful proofreader", "proofreader", {"md", "txt", "tex"}),
    ("user.txt", "<target>", "<text>", {"md", "txt", "tex"}),
])
def test_what_changes_the_hash(tmp_path, monkeypatch, name, old, new, changed):
    before = {f: prompt_fingerprint(f) for f in ("md", "txt", "tex")}
    (tmp_path / "prompts").mkdir()
    for file in runlog.PROMPT_FILES:
        text = (runlog.REPO_DIR / "prompts" / file).read_text(encoding="utf-8")
        assert name != file or old in text
        (tmp_path / "prompts" / file).write_text(text.replace(old, new) if name == file else text,
                                                 encoding="utf-8")
    monkeypatch.setattr(runlog, "REPO_DIR", tmp_path)
    assert {f for f in before if prompt_fingerprint(f) != before[f]} == changed
