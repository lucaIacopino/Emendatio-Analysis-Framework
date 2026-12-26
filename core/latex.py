"""What is prose and what is not in a LaTeX text (D-90, D-91).

This is not a LaTeX parser: it finds, from left to right, the parts that are not
prose. One scan is used for everything, so that chunking, structure, protection of
the markup and colours agree on what a comment or a formula is.

What it does not know: commands defined by the author (e.g. `\\be ... \\ee` for an
equation) are ordinary commands, and their arguments are prose.
"""

import re
from bisect import bisect_right
from dataclasses import dataclass

# environments whose content is copied as it is, not LaTeX prose
VERBATIM = {"verbatim", "lstlisting", "minted", "comment"}
DISPLAY_MATH = {"equation", "align", "gather", "multline", "eqnarray", "displaymath",
                "flalign", "alignat"}
TABLES = {"tabular", "tabularx", "array"}
# commands with arguments that are not prose -> how many {...} (the [...] before them
# are not prose either). \\cite and \\ref have many variants: see _not_prose_arguments.
NOT_PROSE = {
    "label": 1, "url": 1, "href": 1, "hyperref": 0, "includegraphics": 1, "input": 1,
    "include": 1, "bibliography": 1, "bibliographystyle": 1, "bibitem": 1,
    "usepackage": 1, "documentclass": 1, "begin": 1, "end": 1, "vspace": 1, "hspace": 1,
}
_CITE = re.compile(r"[A-Za-z]*cite[A-Za-z]*")           # \\cite, \\citep, \\textcite...
_REF = re.compile(r"[A-Za-z]*ref(range)?")              # \\ref, \\eqref, \\autoref, \\cref...

_TOKEN = re.compile(r"""\\begin\{(?P<env>[A-Za-z]+)\*?\}
                      | \\(?P<verb>verb|lstinline)\*?(?![A-Za-z])
                      | \\(?P<math>[(\[])
                      | \\(?P<name>[A-Za-z@]+)\*?
                      | \\(?P<symbol>[^A-Za-z@])
                      | (?P<comment>%[^\n]*)
                      | (?P<dollar>\$\$?)""", re.X)
_BLANK_LINE = re.compile(r"\n[ \t]*\n")
_COMMENT = re.compile(r"(?<!\\)(?:\\\\)*(%[^\n]*)")
_BEGIN_DOCUMENT = re.compile(r"\\begin\{document\}")
_COMMENT_LINES = re.compile(r"(?:^[ \t]*%[^\n]*(?:\n|\Z))+", re.M)


@dataclass(frozen=True)
class Piece:
    """A part of the text that is not prose: source[start:end]."""

    start: int
    end: int
    kind: str           # "outside" (before \\begin{document}, after \\end{document}),
                        # "verbatim", "display", "table", "math" (inline), "comment",
                        # "command" (its name) or "argument" (one that is not prose)
    command: str = ""   # for an argument: the command it belongs to


def _paragraph_end(source: str, start: int) -> int:
    blank = _BLANK_LINE.search(source, start)
    return blank.start() if blank else len(source)


def _environment_end(source: str, name: str, start: int) -> int:
    """End of the environment opened just before `start`, with others of the same name
    inside it. Never closed: the paragraph (TeX would stop there)."""
    token = re.compile(rf"\\\\|\\%|%[^\n]*|\\(begin|end)\{{{name}\*?\}}")
    depth = 1
    for match in token.finditer(source, start):
        depth += {"begin": 1, "end": -1}.get(match.group(1), 0)
        if depth == 0:
            return match.end()
    return _paragraph_end(source, start)


def _closing(source: str, start: int, mark: str) -> int | None:
    """End of the first `mark` from `start` on, in the same paragraph."""
    end = _paragraph_end(source, start)
    token = re.compile(rf"(?P<mark>{re.escape(mark)})|\\.", re.S)
    match = next((m for m in token.finditer(source, start, end) if m.group("mark")), None)
    return match.end() if match else None


def braced_end(source: str, start: int) -> int | None:
    """Position after the brace that closes the one opened just before `start`."""
    depth, i = 1, start
    while i < len(source):
        if source[i] == "\\":
            i += 2                          # an escaped character, e.g. \{
            continue
        depth += {"{": 1, "}": -1}.get(source[i], 0)
        i += 1
        if depth == 0:
            return i
    return None


def _not_prose_arguments(name: str) -> int | None:
    if name in NOT_PROSE:
        return NOT_PROSE[name]
    return 1 if _CITE.fullmatch(name) or _REF.fullmatch(name) else None


def _arguments(source: str, start: int, name: str, count: int) -> list[tuple[int, int]]:
    """The first `count` {...} right after a command, with the [...] before them; an
    environment has them after its name too: \\begin{figure}[t]."""
    spans, position = [], start
    while True:
        after = bool(spans) and count == 0              # all the {...} have been found
        while source[position:position + 1] in (" ", "\t"):
            position += 1
        opening = source[position:position + 1]
        if opening == "[" and (not after or name == "begin"):
            end = source.find("]", position, _paragraph_end(source, position)) + 1
        elif opening == "{" and count > 0:
            count -= 1
            end = braced_end(source, position + 1) or 0
        else:
            return spans
        if not end:                         # never closed: broken source
            return spans
        spans.append((position, end))
        position = end


def _verbatim_command_end(source: str, start: int) -> int:
    """End of \\verb|...| or \\lstinline[...]{...}, whose name ends at `start`."""
    if source[start:start + 1] == "[":
        start = source.find("]", start) + 1 or start
    mark = source[start:start + 1]
    line_end = source.find("\n", start)
    line_end = len(source) if line_end < 0 else line_end
    if mark == "{":
        return braced_end(source, start + 1) or line_end
    closing = source.find(mark, start + 1, line_end) if mark else -1
    return closing + 1 if closing >= 0 else line_end


def scan(source: str) -> list[Piece]:
    """The parts of a LaTeX text that are not prose, in order, not overlapping. A piece
    of a document (no \\begin{document}) is all body."""
    pieces, position = [], 0
    comments = [m.span(1) for m in _COMMENT.finditer(source)]
    for match in _BEGIN_DOCUMENT.finditer(source):
        if not any(start <= match.start() < end for start, end in comments):
            pieces.append(Piece(0, match.end(), "outside"))
            position = match.end()
            break

    while (match := _TOKEN.search(source, position)) is not None:
        start, position = match.span()
        env, name = match["env"], match["name"]
        if env in VERBATIM:
            closing = re.compile(rf"\\end\{{{env}\*?\}}").search(source, position)
            position = closing.end() if closing else len(source)
            pieces.append(Piece(start, position, "verbatim"))
        elif env in DISPLAY_MATH or env in TABLES:
            position = _environment_end(source, env, position)
            pieces.append(Piece(start, position, "table" if env in TABLES else "display"))
        elif match["verb"]:
            position = _verbatim_command_end(source, position)
            pieces.append(Piece(start, position, "argument", match["verb"]))
        elif match["math"]:
            end = _closing(source, position, r"\]" if match["math"] == "[" else r"\)")
            if end is None and match["math"] == "[":
                end = _paragraph_end(source, position)
            if end is not None:
                position = end
                pieces.append(Piece(start, end, "display" if match["math"] == "[" else "math"))
        elif match["dollar"]:
            end = _closing(source, position, match["dollar"])
            if end is None and match["dollar"] == "$$":
                end = _paragraph_end(source, position)
            if end is not None:             # a lone "$" is left where it is
                position = end
                pieces.append(Piece(start, end, "display" if match["dollar"] == "$$" else "math"))
        elif match["comment"]:
            pieces.append(Piece(start, position, "comment"))
        else:                               # a command, or a symbol such as \% or \\
            name = env and "begin" or name or match["symbol"]
            end = start + len("\\begin") if env else position
            if source.startswith("\\end{document}", start):
                pieces.append(Piece(start, len(source), "outside"))
                break
            pieces.append(Piece(start, end, "command"))
            position = end
            count = _not_prose_arguments(name)
            if count is not None:
                for a, b in _arguments(source, end, name, count):
                    pieces.append(Piece(a, b, "argument", name))
                    position = b
    return pieces


def _merged(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Spans in order, joined where they touch."""
    result: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def has_prose(text: str) -> bool:
    """True if something is left to read once what is not prose is taken away."""
    position = 0
    for piece in scan(text) + [Piece(len(text), len(text), "end")]:
        if any(c.isalpha() for c in text[position:piece.start]):
            return True
        position = piece.end
    return False


def blocks(source: str) -> list[tuple[str, int, int]]:
    """Paragraphs ("text") and parts that are never sent to the model ("code"), in
    order: the preamble, verbatim environments, displayed formulas, tables, lines that
    are only a comment, and paragraphs without prose (e.g. only \\end{table})."""
    pieces = scan(source)
    hidden = [(p.start, p.end) for p in pieces
              if p.kind in ("outside", "verbatim", "display", "table")]
    comments = {p.start for p in pieces if p.kind == "comment"}
    for match in _COMMENT_LINES.finditer(source):
        first = source.index("%", match.start())
        if first in comments:               # not inside one of the parts above
            hidden.append((match.start(), match.end()))
    hidden = _merged(hidden)

    found, position = [], 0
    for start, end in hidden + [(len(source), len(source))]:
        paragraph = position
        for blank in _BLANK_LINE.finditer(source, position, start):
            found.append(("text", paragraph, blank.start()))
            paragraph = blank.end()
        found.append(("text", paragraph, start))
        found.append(("code", start, end))
        position = end
    result: list[tuple[str, int, int]] = []
    for kind, start, end in found:          # without the spaces at both ends
        text = source[start:end]
        if not text.strip():
            continue
        start += len(text) - len(text.lstrip())
        end -= len(text) - len(text.rstrip())
        if kind == "text" and not has_prose(source[start:end]):
            kind = "code"
        if kind == "code" and result and result[-1][0] == "code":
            start = result.pop()[1]         # one part, not many small ones in a row
        result.append((kind, start, end))
    return result


def uncut(text: str):
    """A function that says if `text` can be cut at a position: not inside an open
    group {...}, a formula, a comment or an argument that is not prose."""
    closed = [(p.start, p.end) for p in scan(text) if p.kind != "command"]
    depth, opened, position = 0, 0, 0
    for piece in scan(text) + [Piece(len(text), len(text), "end")]:
        for i in range(position, piece.start):
            if text[i] == "{":
                opened = i if depth == 0 else opened
                depth += 1
            elif text[i] == "}" and depth > 0:
                depth -= 1
                if depth == 0:
                    closed.append((opened, i + 1))
        position = piece.end
    if depth:
        closed.append((opened, len(text) + 1))
    closed = _merged(closed)
    starts = [start for start, _ in closed]

    def allowed(position: int) -> bool:
        i = bisect_right(starts, position - 1) - 1          # the last one that starts before
        return i < 0 or position >= closed[i][1]
    return allowed


def abstract_span(source: str) -> tuple[int, int] | None:
    """(start, end) of the text of the abstract, without its \\begin and \\end."""
    names = [p for p in scan(source) if p.kind == "argument" and p.command in ("begin", "end")
             and source[p.start:p.end] == "{abstract}"]
    opening = next((p for p in names if p.command == "begin"), None)
    if opening is None:
        return None
    closing = next((p for p in names if p.command == "end"), None)
    text = source[opening.end:closing.start - len("\\end") if closing else len(source)]
    start = opening.end + len(text) - len(text.lstrip())
    end = opening.end + len(text.rstrip())
    return (start, end) if start < end else None
