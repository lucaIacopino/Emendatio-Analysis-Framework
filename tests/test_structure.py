"""Chapters and sections per format (redesign, phase 2). Run: pytest"""

import pytest

from core.structure import Structure

SAMPLE = open("samples/long_sample.md", encoding="utf-8").read()

MD = """# Introduction

Opening text.

## Motivation

Why.

### Detail

Deeper headings stay in the section.

## Goals ##

What.

# Method

```python
# not a heading
```

Text.
"""


def outline(structure):
    """[(chapter title, [(section title, line)])]: easy to compare and to read."""
    return [(c.title, [(s.title, s.line) for s in c.sections]) for c in structure.chapters]


def assert_covers(structure, source):
    """Sections are contiguous, in order, and cover the whole text."""
    position = 0
    for number, section in enumerate(structure.sections):
        assert (section.index, section.start) == (number, position)
        assert section.end >= section.start
        position = section.end
    assert position == len(source)
    for chapter in structure.chapters:
        assert chapter.start == chapter.sections[0].start
        assert chapter.end == chapter.sections[-1].end
        assert all(s.chapter == chapter.index for s in chapter.sections)


def test_markdown_chapters_and_sections():
    structure = Structure(MD, "md")
    assert outline(structure) == [
        ("Introduction", [(None, 1), ("Motivation", 5), ("Goals", 13)]),
        ("Method", [(None, 17)]),
    ]
    assert_covers(structure, MD)


def test_the_sample_is_one_chapter_with_its_sections():
    structure = Structure(SAMPLE, "md")
    [chapter] = structure.chapters
    assert chapter.title == "Energy-Aware Training of Neural Networks"
    assert [s.title for s in chapter.sections] == [
        None, "Introduction", "Measuring Energy Consumption",
        "Techniques for Efficient Training", "Accuracy and Efficiency", "Reproducibility",
        "Structure of the Thesis"]
    assert_covers(structure, SAMPLE)


def test_position_to_section_at_the_borders():
    structure = Structure(MD, "md")
    start = MD.index("## Motivation")
    assert structure.section_at(start - 1).title is None
    assert structure.section_at(start).title == "Motivation"
    assert structure.section_at(MD.index("Deeper")).title == "Motivation"
    assert structure.chapter_at(MD.index("Why.")).title == "Introduction"
    assert structure.section_at(len(MD)).chapter == 1


def test_text_before_the_first_heading_has_no_title():
    source = "Preface.\n\n## Early section\n\nx\n\n# Chapter\n\ny\n"
    structure = Structure(source, "md")
    assert outline(structure) == [(None, [(None, 1), ("Early section", 3)]),
                                  ("Chapter", [(None, 7)])]
    assert_covers(structure, source)


def test_a_section_first_does_not_create_an_empty_part():
    source = "## Only a section\n\ntext\n"
    structure = Structure(source, "md")
    assert outline(structure) == [(None, [("Only a section", 1)])]
    assert structure.has_headings
    assert_covers(structure, source)


@pytest.mark.parametrize("line", [
    "#hashtag, no space",
    "    # four spaces: code",
    "<!-- # in a comment -->",
    "<!--\n# in a long comment\n-->",
    "~~~\n# in a code block\n~~~",
    "text # in the middle",
    "- item\n---",
    "| table |\n---",
    "a paragraph\non two lines\n---",
])
def test_lines_that_are_not_markdown_headings(line):
    source = f"Text.\n\n{line}\n\nText.\n"
    structure = Structure(source, "md")
    assert outline(structure) == [(None, [(None, 1)])]
    assert not structure.has_headings


def test_underlined_markdown_headings():
    source = "Chapter\n=======\n\ntext\n\nSection\n---\n\nmore\n"
    assert outline(Structure(source, "md")) == [("Chapter", [(None, 1), ("Section", 6)])]


def test_front_matter_is_not_a_heading():
    source = "---\n\ntitle: My thesis\n---\n\n# Chapter\n"
    assert outline(Structure(source, "md")) == [(None, [(None, 1)]), ("Chapter", [(None, 6)])]


TEX = r"""\documentclass{report}
\begin{document}
\chapter[Short]{Introduction to \emph{Emendatio}}
Text with 50\% of \{braces\}.
\section{Motivation}
% \section{Commented out}
\begin{verbatim}
\section{In verbatim}
\end{verbatim}
\subsection{Deeper}
\section*{A title
  on two lines}
\chapter{Method}
\end{document}
"""


def test_latex_chapters_and_sections():
    structure = Structure(TEX, "tex")
    assert outline(structure) == [
        (None, [(None, 1)]),
        (r"Introduction to \emph{Emendatio}",
         [(None, 3), ("Motivation", 5), ("A title on two lines", 11)]),
        ("Method", [(None, 13)]),
    ]
    assert_covers(structure, TEX)


def test_an_escaped_percent_does_not_hide_a_heading():
    source = "Up to 50\\% more. \\section{Next}\n"
    structure = Structure(source, "tex")
    assert [c.title for c in structure.chapters] == [None, "Next"]
    assert structure.chapters[1].start == source.index("\\section")
    assert_covers(structure, source)


def test_a_latex_heading_never_closed_is_ignored():
    assert not Structure("\\section{Broken\n\ntext\n", "tex").has_headings


@pytest.mark.parametrize("doc_format", ["txt", "unknown"])
def test_other_formats_are_one_block(doc_format):
    structure = Structure(MD, doc_format)
    assert outline(structure) == [(None, [(None, 1)])]
    assert not structure.has_headings
    assert_covers(structure, MD)


def test_empty_text():
    for doc_format in ("md", "txt", "tex"):
        structure = Structure("", doc_format)
        assert outline(structure) == [(None, [(None, 1)])]
        assert structure.section_at(0).index == 0


def test_escaped_braces_in_a_latex_title():
    source = "\\section{The set \\} and more}\n"
    assert [c.title for c in Structure(source, "tex").chapters] == [r"The set \} and more"]


ARTICLE = r"""\documentclass{article}
\begin{document}
% \chapter{Commented out}
\begin{abstract}Text.\end{abstract}
\section{Introduction}
\subsection{Motivation}
\subsubsection{Deeper}
\section*{Method}
\subsection*[Short]{Setup}
\begin{verbatim}
\chapter{In verbatim}
\end{verbatim}
\end{document}
"""


def test_a_latex_article_has_sections_as_chapters():
    """Without \\chapter (commented or in a listing does not count) one level up (Q-23)."""
    structure = Structure(ARTICLE, "tex")
    assert outline(structure) == [
        (None, [(None, 1)]),
        ("Introduction", [(None, 5), ("Motivation", 6)]),
        ("Method", [(None, 8), ("Setup", 9)]),
    ]
    assert_covers(structure, ARTICLE)


def test_one_chapter_is_enough_to_use_the_levels_of_a_report():
    """The same text, with a \\chapter at the end: subsections stay in their section."""
    source = ARTICLE.replace("\\end{document}", "\\chapter*{Last}\n\\end{document}")
    assert outline(Structure(source, "tex")) == [
        (None, [(None, 1), ("Introduction", 5), ("Method", 8)]), ("Last", [(None, 13)])]


def test_a_single_markdown_title_is_one_chapter():
    """Decided on purpose: the levels of Markdown never change (Q-23)."""
    source = "# Title\n\n## One\n\n### Deeper\n\n## Two\n"
    assert outline(Structure(source, "md")) == [("Title", [(None, 1), ("One", 3), ("Two", 7)])]
