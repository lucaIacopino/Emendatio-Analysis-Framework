"""Syntax highlighting (D-73) and soft wrapping of the source view. Run: pytest"""

import random

import pytest
from rich.cells import cell_len

from ui.syntax import syntax_spans
from ui.wrap import displayable, wrap_line


def kinds(text, doc_format):
    """character by character, the kind that wins (None: prose)"""
    result = [None] * len(text)
    for start, end, kind in syntax_spans(text, doc_format):
        result[start:end] = [kind] * (end - start)
    return result


def kind_of(text, fragment, doc_format="md"):
    """The kind of `fragment`, which must be the same for all its characters."""
    start = text.index(fragment)
    found = set(kinds(text, doc_format)[start:start + len(fragment)])
    assert len(found) == 1, found
    return found.pop()


MD = """# Title of *all*

Plain snake_case prose, **bold** and [a link](http://x.y).

- item
1. first

> quote

`inline` text <!-- a note -->

```python
x = "# not a title"
```
"""


@pytest.mark.parametrize("fragment, kind", [
    ("# ", "markup"), ("Title of", "heading"), ("Plain snake_case prose", None),
    ("**", "markup"), ("bold", None), ("[", "markup"), ("a link", None),
    ("](http://x.y)", "markup"), ("- ", "markup"), ("item", None), ("1.", "markup"),
    (">", "markup"), ("quote", None), ("`inline`", "code"), ("<!-- a note -->", "comment"),
    ("```python\nx = \"# not a title\"\n```", "code"),
])
def test_markdown(fragment, kind):
    text = MD
    if fragment in ("# ", "- "):
        fragment = fragment.strip()
    assert kind_of(text, fragment) == kind


TEX = r"""\section{Method}
We use \emph{ten} runs, 50\% of $x_1$. % a comment
\begin{verbatim}
\section{code}
\end{verbatim}
"""


@pytest.mark.parametrize("fragment, kind", [
    (r"\section", "command"), ("Method", "heading"), ("We use", None), (r"\emph", "command"),
    ("ten", None), (r"\%", "command"), (" of ", None), ("$x_1$", "math"),
    ("% a comment", "comment"), (r"\section{code}", "code"),
])
def test_latex(fragment, kind):
    assert kind_of(TEX, fragment, "tex") == kind


def test_plain_text_has_no_markup():
    assert syntax_spans(MD, "txt") == [] == syntax_spans(MD, "unknown")


# --- wrapping -----------------------------------------------------------------------
def test_wrap_between_words():
    text = "one two three four"
    assert [text[a:b] for a, b in wrap_line(text, 9)] == ["one two ", "three ", "four"]
    assert wrap_line("short", 9) == [(0, 5)]
    assert wrap_line("", 9) == [(0, 0)]


def test_wrap_splits_a_word_longer_than_the_row():
    text = "a verylongword b"
    assert [text[a:b] for a, b in wrap_line(text, 6)] == ["a ", "verylo", "ngword ", "b"]


def test_wrap_random_lines_covers_everything_and_fits():
    rng = random.Random(3)
    for _ in range(500):
        text = "".join(rng.choice("ab  漢🪐é") for _ in range(rng.randint(0, 60)))
        width = rng.randint(2, 20)
        rows = wrap_line(text, width)
        assert "".join(text[a:b] for a, b in rows) == text
        assert all(cell_len(text[a:b].rstrip()) <= width for a, b in rows)
        assert all(a < b for a, b in rows) or text == ""


def test_control_characters_keep_the_positions():
    assert displayable("a\tb\x1b[31m\x07é") == "a b·[31m·é"
