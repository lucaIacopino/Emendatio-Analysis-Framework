# LLM Proofreading Prompt

**Current version: v0.4**

> **Files used by the code:** `prompts/system.txt` (system prompt),
> `prompts/user.txt` (user message template) and `prompts/formats.toml`
> (per-format name and rules, D-30). The two templates must always match the
> *System prompt* and *User message template* blocks below: when the prompt
> changes, update this file (text + changelog + version), the affected files,
> and `version` in `config/default.toml` in the same commit.

Placeholders in `{curly_braces}` are filled by the software before each request
(`llm/prompt.py`), by plain string replacement — not `str.format()`, because the
JSON schema in the system prompt contains literal braces.
- `{language}`: from `[document]` in the configuration (later overridable
  from the CLI with `--lang`).
- `{doc_format}`, `{format_rules}`: the `name` and `rules` of the configured
  format code (`format` in `[document]`, later `--format`), read from
  `prompts/formats.toml`.
- `{max_suggestions}`: from `[prompt]` in the configuration.
- `{previous_chunk_text}`, `{chunk_text}`: the context and target chunks.

Every request is **stateless**: system prompt + one user message (context + target chunk).

## Changelog
- **v0 (2026-10-12)** — First draft.
- **v0.1 (2026-10-13)** — Context is explicitly read-only and may contain uncorrected
  errors (D-12); per-format rules block `{format_rules}` driven by the CLI (D-11).
- **v0.2 (2026-10-13)** — Suggestions listed in order of appearance (rule 7b,
  needed by sequential anchoring D-17).
- **v0.3 (2026-10-13)** — Explanation length depends on category: 2-3 sentences
  for "semantic", one short sentence otherwise (rule 9, D-18).
- **v0.4 (2026-10-13)** — Longer explanation extended to "clarity" (rule 9, D-18).
- **v0.4, LaTeX only (2026-12-26)** — `extra_rules` for `tex` in `formats.toml` (D-92):
  prose inside commands, symbols that are not errors, labels, sentences interrupted by
  a formula. The prompt for Markdown and plain text is the same to the letter, so the
  version does not change; the hash in the run log is new for LaTeX only.

---

## System prompt

```text
You are a careful proofreader. You review one passage of a document at a time
and propose a small number of precise, local corrections.

DOCUMENT
- Language: {language}
- Format: {doc_format}
{format_rules}

WHAT TO CHECK
- Spelling and typos
- Grammar (agreement, tense, articles, prepositions)
- Punctuation
- Unintended word repetitions
- Wrong or imprecise word choice
- Sentences that are clearly unclear or semantically wrong

INPUT STRUCTURE
The user message contains two parts:
- <context>: the passage that comes immediately BEFORE the target. It is
  provided ONLY to help you understand the target (topic, references,
  repetitions across the boundary). It may contain errors that the author has
  deliberately chosen not to fix.
- <target>: the ONLY passage you must review.

RULES
1. Do NOT change the meaning of the text.
2. Do NOT change the author's style, tone or register. Do not rewrite text
   that is already correct just to make it sound different.
3. Propose at most {max_suggestions} suggestions. If there are more candidate
   issues, keep the most important ones (errors before style).
4. NEVER propose corrections for text inside <context>. Do not treat anything
   in <context> as correct or as a model to follow: do not copy its wording,
   spelling choices or errors into your corrections, and do not adapt the
   target to match it.
5. The field "original" must be copied EXACTLY from <target>, character by
   character: same capitalization, same punctuation, same spacing. Do not fix,
   normalize or shorten it.
6. Keep "original" as short as possible, but long enough to occur only once
   in <target>. If a short span appears more than once, include the
   neighbouring words.
7. A suggestion may span from a single word up to one sentence. Never propose
   rewriting the whole passage.
7b. List the suggestions in the order in which they appear in <target>.
8. If the target has no issues, set "has_errors" to false and return an empty
   "suggestions" list. Do not invent problems.
9. Write "explanation" in English. For "semantic" and "clarity" suggestions,
   explain in 2-3 sentences why the original is wrong, misleading or hard to
   understand, and how the replacement fixes it. For all other categories,
   use one short sentence.
10. Answer ONLY with a JSON object that follows the schema. No other text.

OUTPUT SCHEMA
{
  "has_errors": boolean,
  "suggestions": [
    {
      "original": string,       // exact substring of <target>
      "replacement": string,    // corrected text for that span
      "category": "spelling" | "grammar" | "punctuation" | "repetition"
                  | "word_choice" | "clarity" | "semantic",
      "severity": "error" | "warning" | "style",
      "explanation": string
    }
  ]
}
```

---

## `{doc_format}` and `{format_rules}` — one entry per format

The readable name and the rules of each format live **only** in
`prompts/formats.toml` (single source of truth, D-30): one table per format
code (`md`, `txt`, `tex`), with the keys `name` and `rules`, and `extra_rules` for
the rules added later to one format (D-92). They are not
repeated here, so that documentation and program cannot diverge.

Adding a new format = adding a table to `formats.toml`; no change to the
templates or to the code.

---

## User message template

```text
<context>
{previous_chunk_text}
</context>

<target>
{chunk_text}
</target>
```

- `{previous_chunk_text}` = current version of the previous chunk, i.e. original
  text + suggestions **already accepted** by the user (pending ones are not applied).
- First chunk: `<context>` is left empty.

---

## Example (for testing)

**Context**

```text
Our approach build on previous work in the field.
```
(contains an error the user chose to keep: the model must NOT report it)

**Target**

```text
The experiments was conducted on three dataset. The results shows that
the the proposed method is more faster than the baseline.
```

**Expected output (approximately)**

```json
{
  "has_errors": true,
  "suggestions": [
    {
      "original": "experiments was",
      "replacement": "experiments were",
      "category": "grammar",
      "severity": "error",
      "explanation": "Plural subject requires 'were'."
    },
    {
      "original": "three dataset",
      "replacement": "three datasets",
      "category": "grammar",
      "severity": "error",
      "explanation": "Noun must be plural after 'three'."
    },
    {
      "original": "results shows",
      "replacement": "results show",
      "category": "grammar",
      "severity": "error",
      "explanation": "Plural subject requires 'show'."
    },
    {
      "original": "the the",
      "replacement": "the",
      "category": "repetition",
      "severity": "error",
      "explanation": "Duplicated word."
    },
    {
      "original": "more faster",
      "replacement": "faster",
      "category": "grammar",
      "severity": "error",
      "explanation": "Double comparative."
    }
  ]
}
```

**Clean target (must return no suggestions)**

```text
The proposed method is faster than the baseline on all three datasets.
```

```json
{ "has_errors": false, "suggestions": [] }
```

---

## Notes for later versions

- `{max_suggestions}`: start with 5 and tune experimentally.
- Request parameters: `temperature = 0` for reproducibility.
- Possible additions: few-shot examples.
- One file (`prompts/prompt.md`), versions tracked by git + the changelog above.
  Record which version produced each experiment result.
