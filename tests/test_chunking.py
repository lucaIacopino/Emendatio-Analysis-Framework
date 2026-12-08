"""Unit tests for core/chunking.py. Run from the repository root: pytest"""

from core.chunking import chunk_document, count_words, split_sentences


def words(n: int, word: str = "word") -> str:
    """A sentence of n words, capitalized and ending with a period."""
    return (" ".join([word] * n) + ".").capitalize()


def check_invariants(source: str, chunks) -> None:
    """Chunks are in order, do not overlap, match the source, and cover all non-blank text."""
    pos = 0
    for i, c in enumerate(chunks):
        assert c.id == i
        assert source[c.start:c.end] == c.text
        assert c.start >= pos
        assert source[pos:c.start].strip() == ""      # only whitespace between chunks
        pos = c.end
    assert source[pos:].strip() == ""


def test_paragraph_within_interval_stays_alone():
    source = words(50) + "\n\n" + words(60)
    chunks = chunk_document(source, min_words=40, max_words=200)
    check_invariants(source, chunks)
    assert [c.words for c in chunks] == [50, 60]


def test_short_paragraphs_are_merged_until_min():
    source = "# Title\n\n" + words(10) + "\n\n" + words(50) + "\n\n" + words(60)
    chunks = chunk_document(source, min_words=40, max_words=200)
    check_invariants(source, chunks)
    # heading (2 words) + 10 words + 50 words reach min; the 60-word paragraph stays alone
    assert [c.words for c in chunks] == [62, 60]
    assert chunks[0].text.startswith("# Title")


def test_merging_never_exceeds_max():
    source = words(30) + "\n\n" + words(190)
    chunks = chunk_document(source, min_words=40, max_words=200)
    check_invariants(source, chunks)
    assert [c.words for c in chunks] == [30, 190]


def test_long_paragraph_is_split_at_sentence_ends():
    paragraph = " ".join([words(60)] * 5)          # 300 words, 5 sentences
    chunks = chunk_document(paragraph, min_words=40, max_words=200)
    check_invariants(paragraph, chunks)
    assert all(c.words <= 200 for c in chunks)
    assert all(c.text.endswith(".") for c in chunks)   # cut only after a sentence
    assert sum(c.words for c in chunks) == 300


def test_sentence_longer_than_max_is_split_at_semicolon_then_words():
    sentence = " ".join(["a"] * 150) + "; " + " ".join(["b"] * 150) + "."
    chunks = chunk_document(sentence, min_words=40, max_words=200)
    check_invariants(sentence, chunks)
    assert all(c.words <= 200 for c in chunks)
    assert chunks[0].text.endswith(";")
    huge = " ".join(["w"] * 450) + "."                 # no punctuation at all
    chunks = chunk_document(huge, min_words=40, max_words=200)
    check_invariants(huge, chunks)
    assert [c.words for c in chunks] == [200, 200, 50]


def test_code_block_is_kept_apart_and_not_split():
    source = (words(50) + "\n\n```python\nx = 1\n\n\ny = 2\n```\n\n" + words(50))
    chunks = chunk_document(source, min_words=40, max_words=200)
    check_invariants(source, chunks)
    assert [c.kind for c in chunks] == ["text", "code", "text"]
    assert chunks[1].text.startswith("```python") and chunks[1].text.endswith("```")


def test_code_block_interrupts_merging():
    source = words(10) + "\n\n```\ncode\n```\n\n" + words(10)
    chunks = chunk_document(source, min_words=40, max_words=200)
    check_invariants(source, chunks)
    assert [c.kind for c in chunks] == ["text", "code", "text"]


def test_abbreviations_do_not_end_sentences():
    text = "See Fig. 3 and e.g. the results of Smith et al. in Sec. 2. Then stop. Done."
    sentences = [text[s:e] for s, e in split_sentences(text)]
    assert sentences == ["See Fig. 3 and e.g. the results of Smith et al. in Sec. 2.",
                         "Then stop.", "Done."]


def test_decimals_do_not_end_sentences():
    text = "The value is 3.5 percent. Next one."
    assert [text[s:e] for s, e in split_sentences(text)] == ["The value is 3.5 percent.",
                                                            "Next one."]


def test_ordered_list_numbers_stay_with_their_item():
    text = ("Facts:\n1. The Sun is a star.\n2. A day on Venus is long.\n"
            "3. Saturn has rings.")
    sentences = [text[s:e] for s, e in split_sentences(text)]
    assert sentences == ["Facts:\n1. The Sun is a star.", "2. A day on Venus is long.",
                         "3. Saturn has rings."]


def test_empty_document():
    assert chunk_document("", 40, 200) == []
    assert chunk_document("\n\n   \n", 40, 200) == []


def test_count_words():
    assert count_words("  a b\nc  ") == 3
