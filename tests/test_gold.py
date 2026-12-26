"""D-57: the gold standard of the samples and its consistency checks."""

import shutil

import pytest

from core.chunking import chunk_document
from evaluation.gold import GoldError, load_gold

GOLD = "samples/long_sample.gold.toml"


def test_long_sample_gold_fits_its_text():
    gold = load_gold(GOLD)
    assert len(gold.errors) == 17 and [e.id for e in gold.errors] == list(range(1, 18))
    for error in gold.errors:
        assert gold.text[error.start:error.end] == error.original
        assert error.fragment in gold.text                    # the human-readable fragment
    assert gold.errors[13].expected == ("reduces", "decreases", "lowers")   # #14, semantic


def test_no_inserted_error_is_in_the_code_block():
    """The code block is never sent to the model (D-35): an error there could never be found."""
    gold = load_gold(GOLD)
    code = [c for c in chunk_document(gold.text, 40, 200) if c.kind == "code"]
    assert code
    for error in gold.errors:
        assert not any(c.start <= error.start < c.end for c in code)


@pytest.fixture
def copy(tmp_path):
    """A private copy of the sample and its gold, to break on purpose."""
    shutil.copy("samples/long_sample.md", tmp_path / "long_sample.md")
    shutil.copy(GOLD, tmp_path / "long_sample.gold.toml")
    return tmp_path


def test_a_changed_text_is_refused(copy):
    text = copy / "long_sample.md"
    text.write_text(text.read_text(encoding="utf-8").replace("Introduction", "Intro"),
                    encoding="utf-8")
    with pytest.raises(GoldError, match="changed after"):
        load_gold(copy / "long_sample.gold.toml")


def test_a_byte_order_mark_does_not_move_the_positions(copy):
    """D-87: the gold is about the text, and the mark is not text."""
    text = copy / "long_sample.md"
    text.write_bytes(b"\xef\xbb\xbf" + text.read_bytes())
    assert len(load_gold(copy / "long_sample.gold.toml").errors) == 17


def test_a_text_that_is_not_utf8_is_refused(copy):
    """D-89: a GoldError like the others, so that the comparison table goes on."""
    (copy / "long_sample.md").write_bytes("citt\u00e0".encode("cp1252"))
    with pytest.raises(GoldError, match="long_sample.md' is not saved in UTF-8"):
        load_gold(copy / "long_sample.gold.toml")


def test_a_wrong_position_is_refused(copy):
    gold = copy / "long_sample.gold.toml"
    gold.write_text(gold.read_text(encoding="utf-8").replace("start = 99\nend = 105",
                                                             "start = 98\nend = 104"),
                    encoding="utf-8")
    with pytest.raises(GoldError, match="error 1"):
        load_gold(gold)


def test_overlapping_errors_are_refused(copy):
    gold = copy / "long_sample.gold.toml"
    text = gold.read_text(encoding="utf-8")
    gold.write_text(text + '\n[[error]]\nid = 99\nstart = 99\nend = 105\noriginal = "became"\n'
                    'expected = ["become"]\ncategory = "grammar"\n', encoding="utf-8")
    with pytest.raises(GoldError, match="overlap"):
        load_gold(gold)


def test_a_malformed_entry_is_refused(copy):
    gold = copy / "long_sample.gold.toml"
    gold.write_text(gold.read_text(encoding="utf-8") + '\n[[error]]\nid = 50\n',
                    encoding="utf-8")
    with pytest.raises(GoldError, match="malformed"):
        load_gold(gold)
