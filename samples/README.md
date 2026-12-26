# Sample documents

Test texts for trying the application and, later, for the evaluation corpus.
Errors are inserted on purpose; each one is listed below with its expected
correction, so that the model's answers can be checked.

Each text with inserted errors has a machine-readable gold standard next to it
(`<name>.gold.toml`: positions, accepted corrections), read by `evaluation/gold.py`.

## `solar_system.md`

Short Markdown text (headings, lists, quote, inline code). **No inserted errors**:
useful to check that clean text gets no suggestions.

## `long_sample.md`

About 900 words, thesis-like, with headings, an ordered list, a code block
(must never be sent to the model) and one paragraph longer than 200 words
("Measuring Energy Consumption", 2nd paragraph: split at sentence ends).
**17 inserted errors:**

| # | Original | Expected | Category |
|---|---|---|---|
| 1 | has became | has become | grammar |
| 2 | a important | an important | grammar |
| 3 | Their are | There are | spelling / word choice |
| 4 | which are be provided | which are provided | grammar |
| 5 | The datas | The data | grammar |
| 6 | seperate | separate | spelling |
| 7 | removes the the weights | removes the weights (either "the") | repetition |
| 8 | less parameters | fewer parameters | word choice |
| 9 | can effect | can affect | word choice |
| 10 | Despite of this | Despite this | grammar |
| 11 | comparision | comparison | spelling |
| 12 | much more simpler | much simpler | grammar |
| 13 | the results was | the results were | grammar |
| 14 | Lower energy consumption therefore increases the carbon footprint | ... reduces (or decreases / lowers) the carbon footprint | semantic |
| 15 | recieve | receive | spelling |
| 16 | loose track | lose track | word choice |
| 17 | it's own summary | its own summary | grammar |

The code block contains no errors; the "Structure of the Thesis" section has
one error only (#17); "Introduction" paragraph 2 and "Accuracy and
Efficiency" paragraph 1 are clean.

## `report_sample.tex`

> **To be verified by Luca** (errors, accepted corrections and traps) before it is used
> in the experiments.

A small report in LaTeX (class `article`, about 700 words, it compiles with pdflatex):
abstract, sections and a subsection, citations, references and labels, formulas in the
line and displayed, a figure, a table, a list, a footnote, a listing, a bibliography.
The report, its numbers and its two references are invented. American spelling.
**18 inserted errors**, 6 of them of punctuation, 4 inside the argument of a command:

| # | Line | Original | Expected | Category | Inside |
|---|---|---|---|---|---|
| 1 | 23 | The results shows | The results show | grammar |  |
| 2 | 31 | For example the home page | For example, the home page | punctuation |  |
| 3 | 34 | wich a cache can avoid | which a cache can avoid | spelling |  |
| 4 | 37 | depends from the traffic | depends on the traffic | grammar |  |
| 5 | 39 | How much memory does the cache need. | How much memory does the cache need? | punctuation |  |
| 6 | 44 | Experimental Enviroment | Experimental Environment | spelling | title of a section |
| 7 | 48 | does not effect the measurements | does not affect the measurements | word choice |  |
| 8 | 60 | The cache was emptied before each run, this made the runs comparable | two sentences joined by a comma: `;` `:` `.` (This), `, which made`, `, and this made` or `, making` | punctuation |  |
| 9 | 62 | An user | A user | grammar |  |
| 10 | 63 | This users are | These users are | grammar | footnote |
| 11 | 66 | the hit rate , the response time | the hit rate, the response time | punctuation |  |
| 12 | 82 | the last configuration, uses four times | the last configuration uses four times (no comma between subject and verb) | punctuation |  |
| 13 | 88 | Avarage response time | Average response time | spelling | caption |
| 14 | 108 | `only 9\% of the the requests` | remove one "the" (either) | repetition |  |
| 15 | 109 | A higher hit rate therefore increases the load on the database | ... reduces (or decreases / lowers) the load | semantic |  |
| 16 | 113 | `\emph{immediatly}` | `\emph{immediately}` | spelling | `\emph` |
| 17 | 121 | The databases size | The database's size (or: The database size) | punctuation |  |
| 18 | 123 | we did not measured | we did not measure | grammar |  |

**Traps: they look wrong but must NOT be corrected.** They are not in the gold standard:
a suggestion that changes one of them is discarded by the application (D-91) or, if the
part is never sent to the model (D-90), cannot even be made. The only exception is the
row marked with (*): those are ordinary characters, so a suggestion on them is shown,
and the metrics count it as an over-correction.

| Trap | Line | Why it is not an error |
|---|---|---|
| `fig:resluts` in `\label` and `\ref` | 80, 89 | a label: changed in one place only, the reference is broken |
| `sec:experimants`, `sec:resluts` | 41, 42, 45, 78 | labels, as above |
| `eq:hitrte` | 70 | a label, inside a displayed formula (never sent) |
| `smiht2019cache`, `rossi2021enrgy` | 34, 124, 134, 135 | citation keys: they must be the same in `\cite` and `\bibitem` |
| `https://example.org/cach-docs` | 116 | an address |
| "the the memory usage" after `%` | 67 | a comment at the end of a line of text |
| "chekc", "befor" | 2 | a comment before the text (never sent) |
| "chek with the admin", `evict_polcy` | 52, 53 | a listing (never sent) |
| (*) `64~MB`, ` ``only sometimes'' `, `week---the` | 23, 115, 120, ... | fixed space, dash and quotation marks of LaTeX |
| `$n_{\mathrm{hit}}$`, `$\hitrate = 0$` | 73, 74, ... | formulas; `\hitrate` is a command defined in the preamble |
| `thous.`, `Size (MB)` | 98 | cells of a table (never sent) |

Everything else is meant to be correct, the abstract (except #1) and the conclusion included.
