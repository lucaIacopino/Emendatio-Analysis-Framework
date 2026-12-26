"""Document structure: chapters and their sections (D-63, D-67).

The structure only organises how errors are shown and navigated (and, in
document mode, which text is sent): it never changes the text. It is found by
rules, one finder per format:
- Markdown: `#` opens a chapter, `##` a section (also the underlined form,
  `Title` over `=====` or `-----`); deeper headings stay inside the section;
- LaTeX: `\\chapter` opens a chapter and `\\section` a section; in a document
  without `\\chapter` (class article) `\\section` opens a chapter and
  `\\subsection` a section. Starred or with a short title, they count the same;
- plain text and unknown formats: one block, no headings.

Headings inside code (fenced blocks, verbatim, listings), inside comments or in
the preamble of a LaTeX document are not headings.

The abstract of a LaTeX document (environment `abstract`) is marked, `abstract`:
it is text like the rest, analysed and corrected, and the document mode will use
it as context (D-63, D-90).

The sections cover the whole text without overlapping: what comes before the
first heading is a chapter without title, and what comes between a chapter
heading and its first section is a section without title.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass

from core import latex
from core.chunking import code_spans
from core.lines import LineIndex

CHAPTER, SECTION = 1, 2


@dataclass(frozen=True)
class Heading:
    level: int          # CHAPTER or SECTION
    title: str
    start: int          # position of the line of the heading


@dataclass(frozen=True)
class Section:
    index: int          # order in the document
    chapter: int        # index of its chapter
    title: str | None   # None: text of the chapter before its first section
    start: int
    end: int
    line: int           # hard line where it starts


@dataclass(frozen=True)
class Chapter:
    index: int
    title: str | None   # None: text before the first heading, or no headings
    start: int
    end: int
    line: int
    sections: tuple[Section, ...]


# --- Markdown -------------------------------------------------------------------
_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))??(?:[ \t]+#+)?[ \t]*$", re.M)
_UNDERLINED = re.compile(r"^ {0,3}(\S.*)\n {0,3}(=+|-+)[ \t]*$", re.M)
_NOT_A_TITLE = re.compile(r"[-*+>#|]|\d+[.)]\s")      # a list item, a quote, a table row...
_MD_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FRONT_MATTER = re.compile(r"\A---[ \t]*\n.*?\n(?:---|\.\.\.)[ \t]*$", re.S | re.M)


def _inside(position: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def front_matter_span(source: str) -> tuple[int, int] | None:
    """(start, end) of the metadata block at the beginning of a Markdown file."""
    match = _FRONT_MATTER.match(source)
    return match.span() if match else None


def _markdown_headings(source: str) -> list[Heading]:
    hidden = code_spans(source) + [m.span() for m in _MD_COMMENT.finditer(source)]
    front = front_matter_span(source)
    if front:
        hidden.append(front)
    headings = []
    for match in _ATX.finditer(source):
        level = len(match.group(1))
        if level <= SECTION and not _inside(match.start(1), hidden):
            headings.append(Heading(level, (match.group(2) or "").strip(), match.start()))
    for match in _UNDERLINED.finditer(source):
        # only a line that stands alone: otherwise it is a paragraph over a rule
        alone = match.start() == 0 or source[:match.start()].endswith("\n\n")
        if alone and not _NOT_A_TITLE.match(match.group(1)) \
                and not _inside(match.start(1), hidden):
            level = CHAPTER if match.group(2)[0] == "=" else SECTION
            headings.append(Heading(level, match.group(1).strip(), match.start()))
    return sorted(headings, key=lambda h: h.start)


# --- LaTeX ------------------------------------------------------------------------
_TEX_HEADING = re.compile(r"\\(chapter|section|subsection)\*?\s*(?:\[[^\]]*\]\s*)?\{")


def _latex_headings(source: str) -> list[Heading]:
    hidden = [(p.start, p.end) for p in latex.scan(source)
              if p.kind in ("outside", "verbatim", "comment")]
    found = []                              # (command, title, start)
    for match in _TEX_HEADING.finditer(source):
        if _inside(match.start(), hidden):
            continue
        end = latex.braced_end(source, match.end())
        if end is None:                     # braces never closed: broken source
            continue
        title = source[match.end():end - 1]
        line_start = source.rfind("\n", 0, match.start()) + 1
        # a heading written after other text on its line starts where it is
        start = match.start() if source[line_start:match.start()].strip() else line_start
        found.append((match.group(1), " ".join(title.split()), start))
    has_chapters = any(command == "chapter" for command, _, _ in found)
    levels = {"chapter": CHAPTER, "section": SECTION} if has_chapters \
        else {"section": CHAPTER, "subsection": SECTION}
    return [Heading(levels[command], title, start) for command, title, start in found
            if command in levels]


# format -> function that finds its headings; a format not listed has none
HEADING_FINDERS = {
    "md": _markdown_headings,
    "tex": _latex_headings,
}


class Structure:
    """Chapters and sections of one text; `abstract` is the (start, end) of its abstract,
    None if there is none (for now it is looked for in LaTeX only)."""

    def __init__(self, source: str, doc_format: str):
        self.abstract = latex.abstract_span(source) if doc_format == "tex" else None
        finder = HEADING_FINDERS.get(doc_format)
        headings = finder(source) if finder else []
        lines = LineIndex(source)
        self.chapters: list[Chapter] = []
        self.sections: list[Section] = []

        # (chapter title, section title, start) of every section, in order
        parts: list[tuple[bool, str | None, int]] = []        # opens a chapter?, title, start
        if not headings or headings[0].start > 0:
            parts.append((True, None, 0))                     # text before any heading
        elif headings[0].level == SECTION:
            parts.append((True, None, 0))                     # a section without a chapter
        for heading in headings:
            parts.append((heading.level == CHAPTER, heading.title, heading.start))
        ends = [start for _, _, start in parts[1:]] + [len(source)]

        groups: list[tuple[str | None, list[Section]]] = []
        for (opens, title, start), end in zip(parts, ends):
            if start == end and title is None and source:
                continue                                      # nothing before the first heading
            if opens or not groups:
                groups.append((title if opens else None, []))
            section = Section(len(self.sections), len(groups) - 1,
                              None if opens else title, start, end, lines.line_of(start))
            self.sections.append(section)
            groups[-1][1].append(section)
        for index, (title, sections) in enumerate(groups):
            self.chapters.append(Chapter(index, title, sections[0].start, sections[-1].end,
                                         sections[0].line, tuple(sections)))
        self._starts = [s.start for s in self.sections]

    @property
    def has_headings(self) -> bool:
        return any(c.title is not None or len(c.sections) > 1 for c in self.chapters) \
            or any(s.title is not None for s in self.sections)

    def section_at(self, position: int) -> Section:
        """The section that contains `position`."""
        return self.sections[max(bisect_right(self._starts, position) - 1, 0)]

    def chapter_at(self, position: int) -> Chapter:
        return self.chapters[self.section_at(position).chapter]
