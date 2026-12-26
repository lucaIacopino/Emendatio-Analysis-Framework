"""Protection of the markup: a correction may only change prose (D-91).

The model is told to leave commands, labels and formulas alone, but it is not trusted
(D-06): each suggestion is applied to its chunk, and the parts that are not prose are
compared before and after. If any of them is different, missing or new, the suggestion
is discarded: it is not shown, and the run log says why.

The parts are compared, not the positions: a word can be corrected inside
`\\emph{seperate}` or right next to `~\\ref{fig:one}`, even if the suggestion quotes the
command too, as long as the command comes back identical.
"""

import re
from difflib import SequenceMatcher

from core.anchor import Anchor
from core.latex import scan
from core.spaces import fitted

Part = tuple[str, str]          # what it is, for the reason; its text

_MD_PARTS = re.compile(r"(?P<code>(?<!`)(?P<ticks>`+)(?!`).+?(?<!`)(?P=ticks)(?!`))"
                       r"|(?<=\]\()(?P<target>[^)\s]+)"
                       r"|(?P<url>https?://[^\s<>)]+)", re.S)


def _markdown_parts(text: str) -> list[Part]:
    """Inline code and addresses of links."""
    return [("inline code" if match["code"] else "a URL", match.group())
            for match in _MD_PARTS.finditer(text)]


def _latex_parts(text: str) -> list[Part]:
    """Commands, arguments that are not prose, formulas, comments."""
    names = {"command": "a command", "math": "a formula", "display": "a formula",
             "comment": "a comment", "table": "a table"}
    return [(names.get(p.kind) or (f"the argument of \\{p.command}" if p.command else "code"),
             text[p.start:p.end]) for p in scan(text)]


# format -> (function that finds the parts, characters that must stay the same)
PROTECTED = {
    "md": (_markdown_parts, "`"),
    "tex": (_latex_parts, "\\{}$%"),
}


def forbidden_change(before: str, after: str, doc_format: str) -> str | None:
    """Why the change from `before` to `after` is not allowed; None if it is."""
    if doc_format not in PROTECTED:
        return None
    find, characters = PROTECTED[doc_format]
    old, new = find(before), find(after)
    for op, i, _, j, _ in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if op == "replace" and old[i][0] == new[j][0]:
            return f"changes {old[i][0]}"
        if op != "equal":
            break                               # one more or one less: a character below
    if old != new or [c for c in before if c in characters] != \
            [c for c in after if c in characters]:
        return f"adds, removes or moves markup ({' '.join(characters)})"
    return None


def protect_markup(chunk: str, anchors: list[Anchor], doc_format: str) -> None:
    """Mark the anchors of the suggestions that would change the markup of `chunk`."""
    for anchor in anchors:
        if anchor.start is not None:
            suggestion = fitted(anchor.suggestion, chunk[anchor.start:anchor.end])
            changed = chunk[:anchor.start] + suggestion.replacement + chunk[anchor.end:]
            anchor.discarded = forbidden_change(chunk, changed, doc_format)
