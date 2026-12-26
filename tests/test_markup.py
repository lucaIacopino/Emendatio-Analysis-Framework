"""D-91: a suggestion that would change commands, labels, formulas or comments is
discarded; the prose inside and around them can still be corrected. Run: pytest"""

import pytest

from core.anchor import anchor_suggestions
from core.markup import forbidden_change, protect_markup
from llm.schema import Suggestion

TEXT = (r"\section{The Enviroment}\label{sec:enviroment} The \emph{seperate} resluts in "
        r"Figure~\ref{fig:resluts} shows that $x_i$ is 5\% lower~\cite[see][p. 3]{smiht2019}, "
        r"as in \url{http://a.b/teh}. \item\textbf{Teh} \href{http://a.b/teh}{teh page} "
        r"\footnote{Teh note.} \begin{figure}[t] \includegraphics[width=5cm]{plto} "
        r"\caption[Teh short]{Teh long} \verb|teh code| end % teh comment")


def reason(original, replacement, text=TEXT, doc_format="tex"):
    suggestion = Suggestion(original=original, replacement=replacement, category="spelling",
                            severity="error", explanation="e")
    [anchor] = anchors = anchor_suggestions(text, [suggestion])
    assert anchor.start is not None
    protect_markup(text, anchors, doc_format)
    return anchor.discarded


@pytest.mark.parametrize("original, replacement", [
    ("The Enviroment", "The Environment"),
    (r"\section{The Enviroment}", r"\section{The Environment}"),
    ("seperate", "separate"), (r"\emph{seperate} resluts", r"\emph{separate} results"),
    (r"resluts in Figure~\ref{fig:resluts} shows", r"results in Figure~\ref{fig:resluts} show"),
    ("shows that $x_i$ is", "show that $x_i$ is"), (r"is 5\% lower~\cite", r"was 5\% lower~\cite"),
    (r"\textbf{Teh}", r"\textbf{The}"), ("teh page", "the page"), ("Teh note.", "The note."),
    ("Teh short", "The short"), ("Teh long", "The long"), (r"| end % teh", r"| The end. % teh"),
    (r"lower~\cite", r"lower \cite"), ("The Enviroment", "The Enviroment"),
])
def test_prose_can_be_corrected(original, replacement):
    assert reason(original, replacement) is None


@pytest.mark.parametrize("original, replacement, why", [
    (r"\label{sec:enviroment}", r"\label{sec:environment}", r"changes the argument of \label"),
    ("fig:resluts", "fig:results", r"changes the argument of \ref"),
    ("smiht2019", "smith2019", r"changes the argument of \cite"),
    ("[see]", "[See]", r"changes the argument of \cite"),
    (r"\url{http://a.b/teh}", r"\url{http://a.b/the}", r"changes the argument of \url"),
    (r"\href{http://a.b/teh}", r"\href{http://a.b/the}", r"changes the argument of \href"),
    ("plto", "plot", r"changes the argument of \includegraphics"),
    ("{figure}[t]", "{figure}[h]", r"changes the argument of \begin"),
    ("teh code", "the code", r"changes the argument of \verb"),
    ("$x_i$", "$x_j$", "changes a formula"), ("teh comment", "the comment", "changes a comment"),
    (r"\emph{seperate}", r"\textit{separate}", "changes a command"),
    (r"\item\textbf", r"\items\textbf", "changes a command"),
    ("$x_i$ is", "x_i is", "adds, removes or moves markup"),
    ("seperate} resluts", "separate resluts", "adds, removes or moves markup"),
    (r"5\% lower", "5% lower", "adds, removes or moves markup"),
    (r"5\%", "5 percent", "adds, removes or moves markup"),
    ("resluts in", r"\emph{results} in", "adds, removes or moves markup"),
    (r"\label{sec:enviroment}", "", "adds, removes or moves markup"),
    ("The Enviroment}", "The Environment}}", "adds, removes or moves markup"),
])
def test_markup_cannot_be_changed(original, replacement, why):
    assert reason(original, replacement).startswith(why)


@pytest.mark.parametrize("before, after", [
    (r"\ref{fig:a} and \ref{fig:b}", r"\ref{fig:b} and \ref{fig:a}"), ("a {b} c", "a }b{ c")])
def test_the_order_counts_too(before, after):
    assert forbidden_change(before, after, "tex").startswith("adds, removes or moves markup")


def test_the_example_of_the_log():
    r"""\label{fig:resluts} and \ref{fig:resluts}: one changed alone breaks the reference."""
    assert reason(r"Figure~\ref{fig:resluts} shows", r"Figure~\ref{fig:results} show")
    assert reason(r"Figure~\ref{fig:resluts} shows", r"Figure~\ref{fig:resluts} show") is None


def test_a_line_joined_to_a_comment_would_disappear():
    text = "One % note\ntwo words."
    assert forbidden_change(text, text.replace("\n", " "), "tex") == "changes a comment"
    assert reason("note\ntwo", "note 2", text) is None        # the line break stays (D-97)
    assert reason("note two", "note 2", text) is None


def test_a_quote_that_is_not_exact():
    """Fuzzy anchor: the replacement takes the place of the words of the text."""
    text = r"We see that the \emph{results} are in the table~\ref{tab:a}."
    quote = r"we see that the \emph{results} are in the table~\ref{tab:a}"
    assert reason(quote, quote.replace("we see", "We can see"), text) is None
    assert reason(quote, quote.replace("tab:a", "tab:b"), text) == r"changes the argument of \ref"
    # one letter less: the span found is one short, and a "}" would be left over
    quote = r"We see that the \emph{result} are in the table~\ref{tab:a}"
    assert reason(quote, quote.replace("are", "is"), text).startswith("adds, removes")


def test_not_anchored_is_not_judged():
    suggestion = Suggestion(original="words that are nowhere", replacement="$", category="spelling",
                            severity="error", explanation="e")
    anchors = anchor_suggestions("Short.", [suggestion])
    protect_markup("Short.", anchors, "tex")
    assert anchors[0].discarded is None


MD = "Run `teh_code` and see [teh page](http://a.b/teh) or <https://c.d/teh>, teh end."


@pytest.mark.parametrize("original, replacement, why", [
    ("teh page", "the page", None), ("teh end", "the end", None),
    ("Run `teh_code`", "Start `teh_code`", None),
    ("teh_code", "the_code", "changes inline code"), ("a.b/teh", "a.b/the", "changes a URL"),
    ("c.d/teh", "c.d/the", "changes a URL"),
    ("`teh_code`", "teh_code", "adds, removes or moves markup (`)"),
    ("Run", "`Run`", "adds, removes or moves markup (`)"),
])
def test_inline_code_and_addresses_in_markdown(original, replacement, why):
    assert reason(original, replacement, MD, "md") == why


def test_plain_text_has_no_markup():
    assert forbidden_change("5$ `x` \\y", "6 x", "txt") is None
