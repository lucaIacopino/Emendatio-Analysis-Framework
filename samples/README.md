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
