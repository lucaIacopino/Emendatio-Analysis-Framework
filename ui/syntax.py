"""Syntax highlighting of the source view (D-67 (8), D-73).

One function per format gives the parts of the text that are markup, as
(start, end, kind). It only says *what* a part is; the colours are in
ui/looks.py, muted, so that the colours of the errors stay dominant (D-45).
The text itself is never changed or interpreted (D-16).

Kinds: "heading" (title of a chapter or section), "markup" (symbols),
"command" (LaTeX commands), "math", and the parts that are not prose and are
not analysed: "code" and "comment".
"""

import re

from core.chunking import code_spans
from core.latex import scan
from core.structure import front_matter_span

Span = tuple[int, int, str]

_MD_RULES = [
    ("heading", re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t]*$", re.M)),
    ("markup", re.compile(r"^ {0,3}(#{1,6})(?=[ \t]|$)", re.M)),
    ("markup", re.compile(r"^ {0,3}(=+|-{2,}|\*{3,}|_{3,})[ \t]*$", re.M)),
    ("markup", re.compile(r"^[ \t]*((?:[-*+]|\d+[.)])(?=[ \t]))", re.M)),        # list items
    ("markup", re.compile(r"^[ \t]*(>+)", re.M)),
    ("markup", re.compile(r"(\*+|(?<!\w)_+(?=\w)|(?<=\w)_+(?!\w)|~~)")),
    ("markup", re.compile(r"(!?\[)(?=[^\]\n]*\]\()")),                           # links
    ("markup", re.compile(r"(\]\([^)\n]*\))")),
    ("code", re.compile(r"(`+[^`\n]+`+)")),
    ("comment", re.compile(r"(<!--.*?-->)", re.S)),
]

_TEX_RULES = [
    ("markup", re.compile(r"([{}\[\]&~])")),
    ("command", re.compile(r"(\\(?:[a-zA-Z@]+\*?|[^a-zA-Z\s]))")),
    ("heading", re.compile(r"\\(?:chapter|section|subsection)\*?(?:\[[^\]]*\])?\{([^{}\n]*)\}")),
    ("math", re.compile(r"((?<!\\)\$\$.+?\$\$|(?<!\\)\$[^$\n]+?(?<!\\)\$|\\\[.*?\\\]|\\\(.*?\\\))",
                        re.S)),
    ("comment", re.compile(r"(?<!\\)(?:\\\\)*(%.*)")),
]


def _apply_rules(text: str, rules) -> list[Span]:
    return [(*match.span(1), kind) for kind, rule in rules for match in rule.finditer(text)]


def _markdown(text: str) -> list[Span]:
    spans = _apply_rules(text, _MD_RULES)
    spans += [(start, end, "code") for start, end in code_spans(text)]
    front = front_matter_span(text)
    return spans + ([(*front, "comment")] if front else [])


def _latex(text: str) -> list[Span]:
    return _apply_rules(text, _TEX_RULES) + \
        [(p.start, p.end, "code") for p in scan(text) if p.kind == "verbatim"]


# format -> function; a format not listed (plain text) has no markup
HIGHLIGHTERS = {"md": _markdown, "tex": _latex}


def syntax_spans(text: str, doc_format: str) -> list[Span]:
    """The markup of `text`; where spans overlap, the later one wins."""
    highlighter = HIGHLIGHTERS.get(doc_format)
    return highlighter(text) if highlighter else []
