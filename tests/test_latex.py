"""D-90: what is prose in LaTeX, and how a .tex text is cut into chunks. Run: pytest"""

import random

import pytest

from core.anchor import anchor_suggestions
from core.chunking import chunk_document, count_words
from core.document import Document
from core.external_edit import apply_external_edit, undo_external_edit
from core.latex import blocks, has_prose, scan
from core.structure import Structure
from llm.schema import AnalysisResult, Suggestion
from tests.test_chunking import check_invariants, words

REPORT = r"""% a comment before everything
\documentclass{article}
\newcommand{\rate}{h}
% \begin{document} not here
\title{A title}

\begin{document}
\maketitle

\begin{abstract}
We study a cache.
\end{abstract}

\section{Introduction}
\label{sec:intro}
The cost is 5\% lower % why?
than before~\cite{smith}.
% a line that is only a comment
% and another one
It is
\begin{equation}
  h = \frac{a}{b}   % \end{equation}

\end{equation}
where $h$ is the rate.

\begin{table}[t]
\centering
\caption{The results.}
\begin{tabular}{lr}
Name & Value \\
\begin{tabular}{c} inner \end{tabular} & two \\
\end{tabular}
\end{table}

\begin{verbatim}
\end{document} $ % not the end
\end{verbatim}

The end.
\end{document}
Notes after the end.
"""


def cut(source, low=1, high=200):
    chunks = chunk_document(source, low, high, "tex")
    check_invariants(source, chunks)
    return chunks


def texts(source, kind, **sizes):
    return [c.text for c in cut(source, **sizes) if c.kind == kind]


def test_what_is_sent_and_what_is_not():
    assert texts(REPORT, "text") == [
        "\\begin{abstract}\nWe study a cache.\n\\end{abstract}",
        "\\section{Introduction}\n\\label{sec:intro}\nThe cost is 5\\% lower % why?\n"
        "than before~\\cite{smith}.",
        "It is",
        "where $h$ is the rate.",
        "\\begin{table}[t]\n\\centering\n\\caption{The results.}",
        "The end."]
    code = texts(REPORT, "code")
    assert code[0].startswith("% a comment before") and code[0].endswith("\\maketitle")
    assert code[1] == "% a line that is only a comment\n% and another one"
    assert code[2].startswith("\\begin{equation}") and code[2].endswith("\n\n\\end{equation}")
    assert code[3].startswith("\\begin{tabular}{lr}") and "\\end{table}" in code[3]
    assert code[3].endswith("\\end{verbatim}")              # one part, not three in a row
    assert code[4] == "\\end{document}\nNotes after the end."
    assert len(code) == 5


@pytest.mark.parametrize("hidden", [
    *(rf"\begin{{{name}}} x y \end{{{name}}}" for name in (
        "verbatim", "lstlisting", "minted", "comment", "equation", "equation*", "align", "align*",
        "gather", "gather*", "multline", "multline*", "eqnarray", "eqnarray*", "displaymath",
        "tabular", "tabular*", "tabularx", "array", "verbatim*")),
    r"\[ x \\[2pt] y \]", "$$ x \\$ y $$", "\\[\n x\n\\]", "% only a comment", "  % with spaces",
])
def test_parts_that_are_never_sent(hidden):
    source = f"Before it.\n{hidden}\nAfter it."
    assert texts(source, "text") == ["Before it.", "After it."]
    assert texts(source, "code") == [hidden.strip()]


@pytest.mark.parametrize("shown", [
    r"A $x$ and \(y\) in the line.", r"A line \\[2pt] and another.", "A price of 5\\$ or 6\\$.",
    "Ten % a comment after some text", r"\begin{itemize} \item One. \end{itemize}",
    r"\begin{figure}[t] \caption{A figure.} \end{figure}", r"\footnote{A note.}",
    r"\verb|\begin{equation}| is a command.", "Only 5$ here.", "```Quoted' here''",
    "A formula $x\n% with a comment\n+ y$ on three lines.",
])
def test_parts_that_are_sent(shown):
    assert texts(f"{shown}\n", "text") == [shown] and texts(shown, "code") == []


def test_a_piece_of_a_document_has_no_preamble():
    """E.g. a chapter in its own file, read with \\input by the main one."""
    assert texts("\\chapter{One}\n\nText.\n", "text") == ["\\chapter{One}", "Text."]


@pytest.mark.parametrize("opened", [r"\begin{equation} x", r"\[ x", "$$ x",
                                    r"\begin{tabular}{l} x"])
def test_never_closed_hides_its_paragraph_only(opened):
    """TeX would stop there; the rest of the text must not disappear from the analysis."""
    assert texts(f"{opened}\ny\n\nText.", "text") == ["Text."]


def test_never_closed_verbatim_hides_the_rest():
    assert texts("Text.\n\n\\begin{verbatim}\nx\n\ny", "text") == ["Text."]


@pytest.mark.parametrize("text, prose", [
    (r"\maketitle", False), (r"\end{table}", False), (r"\begin{figure}[htbp]\centering", False),
    (r"\label{fig:one}", False), (r"\includegraphics[width=5cm]{plot}", False), ("$x$,", False),
    (r"\cite[see][p. 3]{smith}", False), (r"\bibliography{refs}", False), ("% note", False),
    (r"\vspace{1em}", False), (r"\input{chapter}", False), (r"\\ --- 12.5", False),
    (r"\item One", True), (r"\section{One}", True), (r"\href{http://a.b}{here}", True),
    (r"\hyperref[sec:a]{here}", True), (r"\emph{a}", True), (r"\cite{a} [sic]", True),
    (r"\cite{a}[sic]", True),
    (r"\caption[Short]{Long}", True), ("$x$ is", True),
])
def test_a_paragraph_without_prose_is_not_sent(text, prose):
    assert has_prose(text) is prose
    assert [kind for kind, _, _ in blocks(text)] == ["text" if prose else "code"]


def test_paragraphs_are_merged_as_in_markdown():
    source = f"\\section{{One}}\n\n{words(10)}\n\n{words(50)}\n\n{words(60)}"
    chunks = cut(source, 40, 200)
    assert [c.words for c in chunks] == [61, 60]


# --- where a long paragraph is cut ---------------------------------------------------------------
def test_a_long_paragraph_is_cut_at_sentences():
    source = " ".join([words(30), r"\emph{Then} it ends.\footnote{As said.}", "``Quoted'' text.",
                       words(30)])
    chunks = cut(source, 5, 35)
    assert [c.text for c in chunks] == [
        words(30) + r" \emph{Then} it ends.\footnote{As said.}", "``Quoted'' text. " + words(30)]


@pytest.mark.parametrize("whole", [
    "\\footnote{One two. Three four. Five six; seven eight. Nine}",
    "$a. B; c d e f g h$", "\\emph{one \\textbf{two. Three} four. Five six seven}",
    "\\cite[See. This one; and that]{a, b, c}", "\\(a. B; c d e f\\)",
    "{one $x. Y$ two. Three four}",
])
def test_never_cut_inside_a_group_or_a_formula(whole):
    source = f"One two three. Four {whole} five. Six seven eight nine ten."
    for size in range(1, 12):
        chunks = cut(source, 1, size)
        assert sum(whole in c.text for c in chunks) == 1
        assert all(c.words <= max(size, count_words(whole) + 1) for c in chunks)


def test_a_group_never_closed_is_not_cut():
    assert len(cut("One two. {Three four. Five six. Seven eight.", 1, 3)) == 2
    # and a brace never opened (its group began in the paragraph before) hides nothing
    assert [c.text for c in cut("One} two. {Three four. Five} six. Seven.", 1, 3)] == [
        "One} two.", "{Three four. Five}", "six. Seven."]


def test_without_commands_it_is_cut_as_in_markdown():
    rng = random.Random(3)
    for _ in range(300):
        source = " ".join(rng.choice(["one", "Two", "three.", "Four;", "e.g.", "why?", "\n\n"])
                          for _ in range(80))
        size = rng.randint(2, 20)
        assert cut(source, 1, size) == chunk_document(source, 1, size, "md")


PARTS = ["word", "Then", "end.", "a;", "{", "}", "\\{", "$", "$$", "\\$", "%", "\\%", "\\\\",
         "\\[", "\\]", "\\(", "\\)", "\\emph{x y}", "\\cite{a b}", "\\label{", "[", "]",
         "\\begin{equation}", "\\end{equation}", "\\begin{tabular}", "\\end{tabular}",
         "\\begin{verbatim}", "\\end{verbatim}", "\\begin{document}", "\\end{document}",
         "\\begin{abstract}", "\\end{abstract}", "\\verb|x y|", "\\verb", "\n", "\n\n", "\\"]


def random_source(rng, size=40):
    return "".join(rng.choice(PARTS) + rng.choice([" ", " ", "\n", ""]) for _ in range(size))


def test_any_text_is_covered_and_nothing_is_lost():
    """Broken LaTeX too: the author may be in the middle of the work."""
    rng = random.Random(4)
    for _ in range(3000):
        source = random_source(rng)
        pieces = scan(source)
        assert all(a.end <= b.start for a, b in zip(pieces, pieces[1:]))
        assert all(0 <= p.start < p.end <= len(source) for p in pieces)
        cut(source, 2, 9)
        structure = Structure(source, "tex")
        if structure.abstract:
            start, end = structure.abstract
            assert source[start:end] == source[start:end].strip() != ""


def test_edits_in_the_external_editor():
    """The parts cut again are the ones a cut of the whole text would give as code."""
    rng, chunker = random.Random(5), lambda text: chunk_document(text, 3, 12, "tex")
    changed = 0
    for _ in range(600):
        source = REPORT if rng.random() < 0.5 else random_source(rng, 60)
        document = Document(source, chunker(source), "tex")
        for item in document.chunks:
            if item.chunk.kind == "text":
                found = [Suggestion(original=w, replacement=w + "s", category="grammar",
                                    severity="error", explanation="e")
                         for w in item.chunk.text.split()[:2]]
                document.set_analysis(item.chunk.id,
                                      AnalysisResult(has_errors=True, suggestions=found),
                                      anchor_suggestions(item.chunk.text, found),
                                      document.context_for(item.chunk.id))
        before = document.corrected_text()
        lines = before.split("\n")
        lines[rng.randrange(len(lines))] = rng.choice(PARTS) + " new " + rng.choice(PARTS)
        text = "\n".join(lines)
        result = apply_external_edit(document, text, chunker)
        if result is None:
            continue
        changed += 1
        new = result.document
        assert new.doc_format == undo_external_edit(new).document.doc_format == "tex"
        assert new.corrected_text() in (text, text[:-1])
        check_invariants(new.source, [c.chunk for c in new.chunks])
        assert [(c.chunk.start, c.chunk.end) for c in new.chunks if c.chunk.kind == "code"] == \
            [(c.start, c.end) for c in chunker(new.source) if c.kind == "code"]
        assert undo_external_edit(new).document.corrected_text() == before
    assert changed > 400


# --- abstract and titles -------------------------------------------------------------------------
def test_the_abstract_is_marked_and_still_analyzed():
    structure = Structure(REPORT, "tex")
    start, end = structure.abstract
    assert REPORT[start:end] == "We study a cache."
    assert any("We study a cache." in text for text in texts(REPORT, "text"))


@pytest.mark.parametrize("source", [
    "\\section{Abstract}\nText.", "% \\begin{abstract}\n% x\n% \\end{abstract}\nText.",
    "\\begin{abstract}\n\\end{abstract}", "\\begin{verbatim}\\begin{abstract}x\\end{abstract}"])
def test_no_abstract(source):
    assert Structure(source, "tex").abstract is None


def test_an_abstract_in_another_format_is_not_looked_for():
    assert Structure("\\begin{abstract}\nx\n\\end{abstract}", "md").abstract is None


def test_an_abstract_never_closed_goes_to_the_end():
    source = "\\begin{abstract} One.\n"
    start, end = Structure(source, "tex").abstract
    assert source[start:end] == "One."


def test_titles_outside_the_document_are_not_titles():
    source = "\\newcommand{\\s}{\\section{No}}\n\\begin{document}\n\\section{Yes}\nx\n" \
             "\\end{document}\n\\section{No}\n"
    assert [c.title for c in Structure(source, "tex").chapters] == [None, "Yes"]
