"""Chunking: split a document into chunks to send to the LLM (see D-26, D-35, D-90).

Rules (D-26):
- a chunk is made of whole paragraphs; a paragraph within [min, max] words
  stays alone;
- consecutive short paragraphs (headings included) are merged until `min`
  is reached, without exceeding `max`;
- a paragraph longer than `max` is split at sentence ends; a sentence still
  longer than `max` is split at ';' or ':', and as a last resort between words;
- fenced code blocks (``` or ~~~) are never sent to the LLM: they become
  chunks of kind "code", so that the whole document is still covered. In LaTeX
  the same holds for all that is not prose (core/latex.py), and a sentence is
  never cut inside a group {...} or a formula (D-90).

Every chunk keeps its position in the source (start, end), so that
corrections can be applied back to the document. Chunks never overlap, are
in document order, and everything outside them is whitespace.
"""

import re
from dataclasses import dataclass
from typing import Callable, Literal

from core import latex

Kind = Literal["text", "code"]

FENCE = re.compile(r"^\s*(```|~~~)")
# A sentence ends with . ! ? (optionally followed by closing quotes/brackets),
# then whitespace, then something that can start a new sentence.
SENTENCE_END = re.compile(r"[.!?][\"')\]]*\s+(?=[A-Z0-9\"'(\[*_#>-])")
# In LaTeX a sentence can also end with a group, "...\\footnote{Like this.} Then", and
# start with a command, "\\emph{Then} ...", or with ``quotation marks''.
SENTENCE_END_TEX = re.compile(r"[.!?][\"')\]}]*\s+(?=[A-Z0-9\"'(\[`\\-])")
# Words that end with a dot but do not end a sentence.
ABBREVIATIONS = {
    "e.g.", "i.e.", "etc.", "et al.", "al.", "vs.", "cf.", "fig.", "figs.",
    "eq.", "eqs.", "sec.", "ch.", "no.", "dr.", "mr.", "mrs.", "ms.", "prof.",
}


@dataclass
class Chunk:
    """A piece of the document: source[start:end] == text."""

    id: int
    kind: Kind          # "text" is analyzed, "code" is shown but never sent
    start: int
    end: int
    text: str

    @property
    def words(self) -> int:
        return count_words(self.text)


@dataclass
class _Unit:
    """Smallest piece used to build chunks: a paragraph or part of one."""

    kind: Kind
    start: int
    end: int
    paragraph: int      # index of the paragraph it comes from
    words: int


def count_words(text: str) -> int:
    return len(text.split())


def _blocks(source: str) -> list[tuple[Kind, int, int]]:
    """Paragraphs (runs of non-blank lines) and fenced code blocks, with offsets."""
    blocks = []
    lines = source.splitlines(keepends=True)
    pos = 0
    start = None          # start of the current text paragraph
    fence_start = None    # start of the current code block
    fence_mark = ""
    for line in lines:
        line_start, pos = pos, pos + len(line)
        stripped = line.strip()
        if fence_start is not None:                       # inside a code block
            if stripped.startswith(fence_mark):
                blocks.append(("code", fence_start, pos))
                fence_start = None
            continue
        match = FENCE.match(line)
        if match:                                         # a code block opens
            if start is not None:
                blocks.append(("text", start, line_start))
                start = None
            fence_start, fence_mark = line_start, match.group(1)
        elif not stripped:                                # blank line: paragraph ends
            if start is not None:
                blocks.append(("text", start, line_start))
                start = None
        elif start is None:                               # a paragraph starts
            start = line_start
    if fence_start is not None:                           # unclosed code block
        blocks.append(("code", fence_start, len(source)))
    elif start is not None:
        blocks.append(("text", start, len(source)))
    # trim whitespace at both ends of each block
    trimmed = []
    for kind, s, e in blocks:
        text = source[s:e]
        s2 = s + (len(text) - len(text.lstrip()))
        e2 = e - (len(text) - len(text.rstrip()))
        if s2 < e2:
            trimmed.append((kind, s2, e2))
    return trimmed


def code_spans(source: str) -> list[tuple[int, int]]:
    """(start, end) of every fenced code block, the same ones chunking leaves out."""
    return [(start, end) for kind, start, end in _blocks(source) if kind == "code"]


# format -> function that finds paragraphs and code; the others are as in Markdown
BLOCK_FINDERS = {"tex": latex.blocks}


def _anywhere(position: int) -> bool:
    return True


def _is_abbreviation(text: str, dot_index: int) -> bool:
    """True if the dot at dot_index ends a known abbreviation (e.g. 'Fig.')."""
    before = text[max(0, dot_index - 7):dot_index + 1].lower()
    return any(before.endswith(" " + a) or before == a or before.endswith("(" + a)
               for a in ABBREVIATIONS) or bool(re.search(r"(^|\s)[a-z]\.$", before))


def _is_list_marker(text: str, dot_index: int) -> bool:
    """True if the dot closes an ordered-list number at the start of a line ('2. ')."""
    line_start = text.rfind("\n", 0, dot_index) + 1
    return text[line_start:dot_index].strip().isdigit()


def split_sentences(text: str, doc_format: str = "md",
                    allowed: Callable[[int], bool] = _anywhere) -> list[tuple[int, int]]:
    """(start, end) of each sentence in text (simple rule-based splitter, D-35).
    `allowed` says where the text can be cut."""
    spans, start = [], 0
    for match in (SENTENCE_END_TEX if doc_format == "tex" else SENTENCE_END).finditer(text):
        if not allowed(match.end()):
            continue
        dot = match.start()
        if text[dot] == "." and (_is_abbreviation(text, dot) or _is_list_marker(text, dot)):
            continue
        end = match.end() - (len(match.group()) - len(match.group().rstrip()))
        spans.append((start, end))
        start = match.end()
    if start < len(text):
        spans.append((start, len(text.rstrip())))
    return [(s, e) for s, e in spans if s < e]


def _split_long(text: str, max_words: int,
                allowed: Callable[[int], bool] = _anywhere) -> list[tuple[int, int]]:
    """Split a single sentence longer than max_words: at ';'/':', then between words.
    A part that cannot be cut anywhere stays whole, even if it is longer."""
    pieces, start = [], 0
    for match in re.finditer(r"[;:]\s+", text):
        if not allowed(match.end()):
            continue
        pieces.append((start, match.start() + 1))
        start = match.end()
    pieces.append((start, len(text)))

    result = []
    for s, e in pieces:
        if count_words(text[s:e]) <= max_words:
            result.append((s, e))
            continue
        words = list(re.finditer(r"\S+", text[s:e]))       # last resort
        cuts = [i for i, word in enumerate(words) if allowed(s + word.start())]
        first = 0
        while first < len(words):
            # the longest group that fits, else the shortest one
            after = [i for i in cuts if i > first] + [len(words)]
            last = max([i for i in after if i <= first + max_words], default=after[0])
            result.append((s + words[first].start(), s + words[last - 1].end()))
            first = last
    return result


def _units(source: str, max_words: int, doc_format: str) -> list[_Unit]:
    """Blocks turned into units; paragraphs longer than max_words split into sentences."""
    units = []
    blocks = BLOCK_FINDERS.get(doc_format, _blocks)(source)
    for paragraph, (kind, start, end) in enumerate(blocks):
        text = source[start:end]
        if kind == "code" or count_words(text) <= max_words:
            units.append(_Unit(kind, start, end, paragraph, count_words(text)))
            continue
        allowed = latex.uncut(text) if doc_format == "tex" else _anywhere
        for s, e in split_sentences(text, doc_format, allowed):
            sentence = text[s:e]
            spans = [(s, e)] if count_words(sentence) <= max_words else \
                [(s + a, s + b) for a, b in
                 _split_long(sentence, max_words, lambda i, s=s: allowed(s + i))]
            for a, b in spans:
                units.append(_Unit("text", start + a, start + b, paragraph,
                                   count_words(text[a:b])))
    return units


def chunk_document(source: str, min_words: int, max_words: int,
                   doc_format: str = "md") -> list[Chunk]:
    """Split source into chunks following D-26 (D-90 for LaTeX)."""
    chunks: list[Chunk] = []
    current: list[_Unit] = []

    def close() -> None:
        if current:
            start, end = current[0].start, current[-1].end
            chunks.append(Chunk(len(chunks), current[0].kind, start, end, source[start:end]))
            current.clear()

    for unit in _units(source, max_words, doc_format):
        if unit.kind == "code":
            close()
            current.append(unit)
            close()
            continue
        if current:
            size = sum(u.words for u in current)
            fits = size + unit.words <= max_words
            same_paragraph = unit.paragraph == current[-1].paragraph
            # same paragraph: fill up to max; new paragraph: only while below min
            if not (fits and (same_paragraph or size < min_words)):
                close()
        current.append(unit)
    close()
    return chunks
