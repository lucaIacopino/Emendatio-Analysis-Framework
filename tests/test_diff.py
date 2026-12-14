"""D-61: what exactly differs between two runs."""

from evaluation.diff import compare_answers, diff_runs, word_diff
from tests.test_metrics import CHUNKS, chunk_of, sug, write_run


def run(tmp_path, **kwargs):
    return write_run(tmp_path, **kwargs)


def test_identical_runs(tmp_path):
    plan = {chunk_of(1).id: [sug("has became", "has become")]}
    lines = diff_runs(run(tmp_path, per_chunk=plan), run(tmp_path, per_chunk=plan))
    assert lines == ["12 of 12 chunks identical"]


def test_one_word_of_an_explanation(tmp_path):
    a = run(tmp_path, per_chunk={chunk_of(1).id: [sug("has became", "has become")]})
    b = run(tmp_path, per_chunk={chunk_of(1).id: [sug("has became", "has become")]})
    record = next(r for r in b if r["result"]["suggestions"])
    record["result"]["suggestions"][0]["explanation"] = "TEST"
    lines = diff_runs(a, b)
    assert "suggestion 1 explanation: [-test-] {+TEST+}" in " ".join(lines)
    assert lines[-1] == "11 of 12 chunks identical"


def test_different_suggestions_and_failures(tmp_path):
    a = run(tmp_path, per_chunk={chunk_of(1).id: [sug("has became", "has become")]})
    b = run(tmp_path, per_chunk={chunk_of(1).id: [sug("has became", "has become"),
                                                  sug("deep", "Deep")]},
            fail={CHUNKS[5].id})
    text = "\n".join(diff_runs(a, b))
    assert "number of suggestions: 1 -> 2" in text
    assert "suggestion 2 only in B: 'deep' -> 'Deep'" in text
    assert "A: answer | B: no usable answer" in text
    assert text.endswith("10 of 12 chunks identical")


def test_chunk_only_in_one_run(tmp_path):
    a = run(tmp_path)
    lines = diff_runs(a, a[:5])
    assert sum("only in A" in line for line in lines) == 7


def test_word_diff():
    assert word_diff("the results show", "the results shows") == \
        "the results [-show-] {+shows+}"
    assert compare_answers({"has_errors": False, "suggestions": []},
                           {"has_errors": False, "suggestions": []}) == []
