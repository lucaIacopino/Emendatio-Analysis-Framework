"""D-59: comparison table of runs, and the flags that make a row not comparable.

Every flag has a run that must raise it, and the clean run must raise none
(a flag shown by mistake would be as misleading as a missing one)."""

import csv
import json
import shutil

from evaluation.compare import compare_runs, dirty_kind, format_table, main, summarize
from tests.test_metrics import CHUNKS, chunk_of, sug, write_run


def save(tmp_path, records, name="2026-12-14_120000_long_sample.jsonl"):
    path = tmp_path / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def clean_records(tmp_path, **kwargs):
    records = write_run(tmp_path / "logs", **kwargs)
    for r in records:
        r["git_commit"] = "abc1234"                 # a committed state, not "-dirty"
        r["git_changes"] = []                       # nothing changed (D-60)
    return records


def test_a_clean_run_has_no_flags(tmp_path):
    row = summarize(save(tmp_path, clean_records(
        tmp_path, per_chunk={chunk_of(1).id: [sug("has became", "has become")]})))
    assert row["flags"] == ""
    assert row["analyzed"] == "12/12" and row["corrected"] == "1/17"
    assert row["model"] == "ollama:qwen3.5:9b" and row["chunks_cfg"] == "40-200"
    assert row["precision"] == "1.000" and row["time_s"] == 24.0
    assert (row["over"], row["no_change"]) == (0, 0)


def test_empty_suggestions_have_their_own_column(tmp_path):
    row = summarize(save(tmp_path, clean_records(tmp_path, per_chunk={
        chunk_of(1).id: [sug("has became", "has become"),
                         sug("energy has both", "energy has both")]})))
    assert (row["over"], row["no_change"], row["precision"]) == (0, 1, "0.500")


def test_partial_run(tmp_path):
    records = clean_records(tmp_path)[:5]           # app closed after 5 chunks
    assert "partial" in summarize(save(tmp_path, records))["flags"]
    records = clean_records(tmp_path, fail={CHUNKS[2].id})
    assert "partial" in summarize(save(tmp_path, records, "2026-12-14_120001_long_sample.jsonl"))["flags"]


def test_context_edited_by_decisions(tmp_path):
    records = clean_records(tmp_path)
    records[3]["input"]["context"] = records[3]["input"]["context"].replace("the", "THE", 1)
    assert "edited-ctx (1)" in summarize(save(tmp_path, records))["flags"]


def test_model_changed_during_the_run(tmp_path):
    records = clean_records(tmp_path)
    for r in records[6:]:
        r["provider"], r["model"] = "ollama-openai", "qwen3.5:9b"
    row = summarize(save(tmp_path, records))
    assert "mixed-model" in row["flags"] and "+" in row["model"]


def test_records_of_another_text(tmp_path):
    records = clean_records(tmp_path)
    records[0]["input"]["target"] = "This paragraph is not in the sample any more."
    row = summarize(save(tmp_path, records))
    assert "text-differs" in row["flags"] and "partial" in row["flags"]


def test_dirty_repository_code_or_other(tmp_path):
    records = clean_records(tmp_path)
    records[0]["git_commit"] = "abc1234-dirty"
    records[0]["git_changes"] = [" M llm/analyze.py", "?? docs_thesis_log.md"]
    assert "dirty (code)" in summarize(save(tmp_path, records))["flags"]
    records[0]["git_changes"] = ["?? docs_thesis_log.md", "?? ui_app.py", " M tests/test_ui.py"]
    assert "dirty (other)" in summarize(save(tmp_path, records))["flags"]


def test_dirty_kinds():
    """Files that can change the results -> code; anything else -> other (D-60)."""
    def kind(*lines):
        return dirty_kind([{"git_commit": "a-dirty", "git_changes": list(lines)}])
    assert kind() == ""
    assert kind("?? prompts/system.txt") == "code"
    assert kind(" M config/default.toml") == "code"
    assert kind("R  llm/old.py -> llm/new.py") == "code"
    assert kind(" M main.py") == "code"
    assert kind("?? samples/new_text.md") == "code"
    assert kind("?? docs_thesis_log.md", " M docs/thesis_log.md", "?? runs/x.jsonl") == "other"
    assert kind("unknown") == "code"                     # git failed: assume the worst
    assert dirty_kind([{"git_commit": "a-dirty"}]) == "unknown"     # older run log
    assert dirty_kind([{"git_commit": "a"}]) == ""


def run_started(tmp_path, load_s, number, **changes):
    """A clean run whose first call took `load_s` to load the model (None: not said)."""
    records = clean_records(tmp_path)
    if load_s is None:
        for r in records:                           # the generic adapter (D-53)
            del r["attempts"][0]["metrics"]["load_s"]
    else:
        records[0]["attempts"][0]["metrics"]["load_s"] = load_s
    for r in records:
        del r["start_state"]                        # logs written before D-81
        r.update(changes)
    return save(tmp_path, records, f"2026-12-14_12000{number}_long_sample.jsonl")


def shown(rows):
    return [(r["start"], r["flags"]) for r in rows]


def test_the_state_at_the_start_is_shown_and_is_not_a_defect(tmp_path):
    cold = [run_started(tmp_path, 6.87, n) for n in (1, 2)]         # a measured value
    warm = [run_started(tmp_path, 0.009, n) for n in (3, 4)]        # the longest one, warm
    unknown = [run_started(tmp_path, None, n) for n in (5, 6)]
    for paths, state in ((cold, "cold"), (warm, "warm"), (unknown, "unknown")):
        assert shown(compare_runs(paths)) == [(state, "")] * 2      # all alike: no flag


def test_runs_that_started_in_different_states(tmp_path):
    """D-81: the ones to put aside are those that are not cold, like the experiments."""
    paths = [run_started(tmp_path, 0.0, 1), run_started(tmp_path, 7.0, 2),
             run_started(tmp_path, None, 3)]
    assert shown(compare_runs(paths)) == [
        ("warm", "mixed-start (warm)"), ("cold", ""), ("unknown", "")]
    assert "2 clean" in format_table(compare_runs(paths))
    assert shown(compare_runs(paths[::2])) == [("warm", ""), ("unknown", "")]


def test_clean_only_compares_the_runs_that_stay(tmp_path):
    dirty = {"git_changes": [" M llm/analyze.py"]}
    warm, cold = run_started(tmp_path, 0.0, 1), run_started(tmp_path, 7.0, 2)
    dirty_cold = run_started(tmp_path, 7.0, 3, **dirty)
    assert shown(compare_runs([warm, dirty_cold], clean_only=True)) == [("warm", "")]
    assert shown(compare_runs([warm, cold, dirty_cold], clean_only=True)) == [("cold", "")]
    dirty_warm = run_started(tmp_path, 0.0, 4, **dirty)
    assert shown(compare_runs([dirty_warm, cold])) == [
        ("warm", "dirty (code), mixed-start (warm)"), ("cold", "")]


def test_times_with_and_without_the_loading(tmp_path):
    """D-86. In the helper every chunk takes 2 s: 24 s, loading included."""
    def times(path):
        row = summarize(path)
        return row["time_s"], row["load_s"], row["net_s"]
    assert times(run_started(tmp_path, 6.874, 1)) == (24.0, 6.87, 17.13)
    assert times(run_started(tmp_path, 0.009, 2)) == (24.0, 0.01, 23.99)
    assert times(run_started(tmp_path, 0, 3)) == (24.0, 0, 24.0)             # 0 is a value
    assert times(run_started(tmp_path, None, 4)) == (24.0, "", "")           # not invented


def test_only_a_loading_time_that_is_in_the_total_is_taken_away(tmp_path):
    first = CHUNKS[0].id
    def row_of(change=None, **kwargs):
        records = clean_records(tmp_path, **kwargs)
        records[0]["attempts"] = json.loads(json.dumps(records[0]["attempts"]))
        if records[0]["attempts"]:
            records[0]["attempts"][0]["metrics"]["load_s"] = 1.5
        if change:
            records[0]["input"]["target"] = change
        row = summarize(save(tmp_path, records))
        return row["time_s"], row["load_s"], row["net_s"]
    assert row_of() == (24.0, 1.5, 22.5)
    assert row_of(extra_records=[(first, [])]) == (24.0, 1.5, "")            # analyzed again
    assert row_of(extra_records=[(CHUNKS[1].id, [])]) == (24.0, 1.5, 22.5)   # another one
    assert row_of("Not in the sample.") == (22.0, 1.5, "")                   # not counted
    assert row_of(fail={first}) == (22.0, "", "")                            # no answer


def test_the_loading_time_of_a_first_try_that_failed(tmp_path):
    """Both tries are in the total; only the first one loaded the model."""
    records = clean_records(tmp_path)
    attempt = records[0]["attempts"][0]
    records[0]["attempts"] = [
        {**attempt, "metrics": {**attempt["metrics"], "load_s": 1.2}}, attempt]
    row = summarize(save(tmp_path, records))
    assert (row["time_s"], row["load_s"], row["net_s"]) == (26.0, 1.2, 24.8)


def run_with(tmp_path, number, version="0.40.11", digest="a" * 64, load_s=7.0, **changes):
    return run_started(tmp_path, load_s, number, ollama_version=version, model_digest=digest,
                       **changes)


def test_version_and_digest_are_shown(tmp_path):
    row = summarize(run_with(tmp_path, 1, digest="sha256:0123456789abcdef"))
    assert (row["ollama"], row["digest"], row["flags"]) == ("0.40.11", "0123456789ab", "")
    old = clean_records(tmp_path)                                    # a log before D-85
    for r in old:
        del r["ollama_version"], r["model_digest"]
    row = summarize(save(tmp_path, old))
    assert (row["ollama"], row["digest"], row["flags"]) == ("unknown", "unknown", "")


def test_runs_with_different_versions_of_ollama(tmp_path):
    """D-85: the reference is the most recent run; what is not known is not different."""
    paths = [run_with(tmp_path, 1, "0.40.9"), run_with(tmp_path, 2, "unknown"),
             run_with(tmp_path, 3), run_with(tmp_path, 4)]
    flags = ["mixed-version (0.40.9)", "", "", ""]
    assert [r["flags"] for r in compare_runs(paths)] == flags
    assert [r["flags"] for r in compare_runs(paths[::-1])] == flags[::-1]    # any order
    assert [r["flags"] for r in compare_runs(paths[1:])] == [""] * 3
    assert len(compare_runs(paths, clean_only=True)) == 3


def test_a_run_to_put_aside_is_not_the_reference(tmp_path):
    good = [run_with(tmp_path, 1), run_with(tmp_path, 2)]
    warm = run_with(tmp_path, 3, "0.41.0", load_s=0.0)               # recent, but warm
    assert [r["flags"] for r in compare_runs([*good, warm])] == [
        "", "", "mixed-start (warm), mixed-version (0.41.0)"]
    assert len(compare_runs([*good, warm], clean_only=True)) == 2
    dirty = [run_with(tmp_path, n, version, git_changes=[" M main.py"])
             for n, version in ((4, "0.40.9"), (5, "0.41.0"))]       # no clean one at all
    assert [r["flags"] for r in compare_runs(dirty)] == [
        "dirty (code), mixed-version (0.40.9)", "dirty (code)"]


def test_the_digest_is_compared_between_runs_of_the_same_model(tmp_path):
    paths = [run_with(tmp_path, 1, digest="b" * 64), run_with(tmp_path, 2),
             run_with(tmp_path, 3, digest="c" * 64, model="gemma4:e4b")]
    assert [r["flags"] for r in compare_runs(paths)] == ["mixed-digest (bbbbbbbbbbbb)", "", ""]


def test_changes_during_a_run(tmp_path):
    def half(**changes):
        records = clean_records(tmp_path)
        for r in records:
            r.update(ollama_version="0.40.11", model_digest="a" * 64)
        for r in records[6:]:
            r.update(changes)
        return save(tmp_path, records)
    row, = compare_runs([half(ollama_version="0.41.0")])
    assert (row["ollama"], row["flags"]) == ("0.40.11 + 0.41.0", "mixed-version")
    changed = half(ollama_version="0.41.0")                          # said once here too
    assert [r["flags"] for r in compare_runs([run_with(tmp_path, 9), changed])] == [
        "", "mixed-version, mixed-start (warm)"]
    row, = compare_runs([half(model_digest="b" * 64)])
    assert (row["digest"], row["flags"]) == ("a" * 12 + " + " + "b" * 12, "mixed-digest")
    row, = compare_runs([half(model_digest="b" * 64, model="gemma4:e4b")])
    assert row["flags"] == "mixed-model"                             # said once
    row, = compare_runs([half(ollama_version="unknown")])            # one failed question
    assert (row["ollama"], row["flags"]) == ("0.40.11", "")


def test_the_command(tmp_path, monkeypatch, capsys):
    warm, cold = run_started(tmp_path, 0.0, 1), run_started(tmp_path, 7.0, 2)
    table = tmp_path / "table.csv"

    def compare(*options):
        monkeypatch.setattr("sys.argv", ["compare", str(cold), str(warm), "--csv", str(table),
                                         *options])
        assert main() == 0
        with table.open(encoding="utf-8") as f:
            return [(r["run"], r["start"], r["flags"]) for r in csv.DictReader(f)]
    assert compare() == [(warm.stem, "warm", "mixed-start (warm)"), (cold.stem, "cold", "")]
    assert compare("--clean-only") == [(cold.stem, "cold", "")]
    assert "1 runs, 1 clean" in capsys.readouterr().out


def test_the_state_written_in_the_log_comes_first(tmp_path):
    path = run_started(tmp_path, 0.0, 1, start_state="unknown")
    assert summarize(path)["start"] == "unknown"


def test_answers_fingerprint(tmp_path):
    """Same answers -> same fingerprint; one word changed in one explanation -> different."""
    first = summarize(save(tmp_path, clean_records(tmp_path, per_chunk={
        chunk_of(1).id: [sug("has became", "has become")]})))
    again = summarize(save(tmp_path, clean_records(tmp_path, per_chunk={
        chunk_of(1).id: [sug("has became", "has become")]}),
        "2026-12-14_120009_long_sample.jsonl"))
    assert first["answers"] == again["answers"] and len(first["answers"]) == 8
    records = clean_records(tmp_path, per_chunk={chunk_of(1).id: [sug("has became", "has become")]})
    changed = next(r for r in records if r["result"]["suggestions"])
    changed["result"]["suggestions"][0]["explanation"] = "TEST"     # same length as "test"
    other = summarize(save(tmp_path, records, "2026-12-14_120010_long_sample.jsonl"))
    assert other["answers"] != first["answers"]
    assert other["f05"] == first["f05"]                 # same metrics, different answers


def test_no_gold_and_unreadable(tmp_path):
    row = summarize(save(tmp_path, clean_records(tmp_path), "2026-12-14_120000_smoke.jsonl"))
    assert row["flags"].startswith("no-gold")          # clean records: no other flag
    assert row["start"] == "warm"                      # known without the gold too
    broken = tmp_path / "2026-12-14_120002_long_sample.jsonl"
    broken.write_text("{not json\n", encoding="utf-8")
    assert summarize(broken)["flags"].startswith("unreadable")
    empty = tmp_path / "2026-12-14_120003_long_sample.jsonl"
    empty.write_text("", encoding="utf-8")
    assert summarize(empty)["flags"].startswith("unreadable")


def test_table_counts_clean_runs(tmp_path):
    rows = [summarize(save(tmp_path, clean_records(tmp_path))),
            summarize(save(tmp_path, clean_records(tmp_path)[:3],
                           "2026-12-14_120005_long_sample.jsonl"))]
    table = format_table(rows)
    assert "2 runs, 1 clean" in table and "partial" in table
