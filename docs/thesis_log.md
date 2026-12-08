# Thesis Log — Emendatio Analysis Framework

Running log of decisions, rationale and material reusable in the thesis.
Updated at every working session. Language: English.

---

## 0. Project summary

**Goal (from supervisor).** A Linux terminal program that supports text proofreading through an LLM, with an interface inspired by `aspell` (and partially by Overleaf).

- **Language / framework:** Python + Textual (TUI).
- **Input formats:** plain text / Markdown (LaTeX was mentioned by the supervisor; for now the format is declared to the LLM in the prompt rather than handled by dedicated parsing — see D-01).
- **Correction languages:** any language the LLM supports, selectable from CLI (like `aspell --lang`).
- **Layout:** original text (left), suggested text (right), commands/details (bottom).
- **Constraint:** corrections must NOT change meaning or style; the number of suggestions must be limited.

**Supervisor addendum.**
- aspell jumps directly to the next error instead of scrolling.
- A pane with a compact list of suggested changes.
- Key bindings to move quickly between suggestions (at least "previous error").
- Evaluate synchronized free scrolling of original and corrected text.

**Repository:** https://github.com/lucaIacopino/Emendatio-Analysis-Framework

---

## 1. Decision log

| ID | Date | Decision | Rationale | Status |
|---|---|---|---|---|
| D-01 | 2026-10-12 | Ignore file-extension-specific handling for now; Markdown considered the most appropriate default. The document format is stated in the LLM prompt. | Keeps the pipeline simple while the core loop is built; the LLM can be told what markup to preserve. | Accepted |
| D-02 | 2026-10-12 | Use **Ollama** for local inference during development. | Exposes an OpenAI-compatible endpoint, so the same client code can later target ChatGPT. Other non-compatible APIs will be added later behind an adapter. | Accepted; client choice revised by D-28 (native Ollama API) |
| D-03 | 2026-10-12 | Start experiments on a **local model** before moving to large hosted LLMs. | Zero cost, fast iteration on prompt and output format, reproducible baseline. | Accepted |
| D-04 | 2026-10-12 | **Chunk IDs are assigned and managed by the software, not by the LLM.** | The ID is only needed for navigation (jump between chunks/suggestions); letting the LLM echo it adds a failure point with no benefit. | Accepted |
| D-05 | 2026-10-12 | LLM output: JSON with an explicit **`has_errors` flag** + a list of suggestions (`original`, `replacement`, `category`, `severity`, `explanation`). | The flag forces an explicit decision and allows a consistency check (`has_errors=true` with an empty list, or vice versa, is a detectable model failure). | Accepted (schema v0) |
| D-06 | 2026-10-12 | Localization strategy: the LLM returns the **verbatim original span**; the software locates it inside the chunk (string search, fuzzy fallback, else discard and log). | LLMs are unreliable at character counting (offsets); full-rewrite + diff loses category/explanation and encourages over-editing. | Accepted, to be validated experimentally |
| D-07 | 2026-10-12 | Architecture split into independent packages: `core/` (document, chunking, suggestions), `llm/` (client, prompts, schema), `ui/` (Textual). | Separation of concerns; core and llm testable without UI; evaluation scripts can run headless. | Accepted |
| D-08 | 2026-10-12 | aspell-style key bindings (accept, ignore, edit, next/prev, undo, ignore-all, save, quit). | Supervisor request; familiar UX for aspell users. | Accepted (details TBD) |
| D-09 | 2026-10-12 | Left sidebar listing chunks with their state (to check / corrected / no errors), navigable with arrow keys. | Fast navigation; implements the supervisor's "compact list of changes" idea at chunk level. | Accepted |
| D-10 | 2026-10-12 | Free scrolling allowed, **synchronized** between original and corrected panes. | Supervisor asked to evaluate it; useful to re-read context. | Accepted |
| D-11 | 2026-10-13 | The document format (and the language) are given **from the CLI** at launch and are injected directly into the prompt (`{doc_format}`, `{format_rules}`, `{language}`). | One single source of truth: the user's CLI choice drives both file handling and LLM instructions; adding a format = adding a rules block, not new code paths. | Accepted |
| D-12 | 2026-10-13 | The previous chunk is sent **only and exclusively as read-only context**. The prompt states explicitly that it may contain uncorrected errors, must not be corrected, and must not be used as a model of style or rules for the target. | Prevents the model from (a) correcting outside the target, (b) "learning" from errors the user chose to keep, (c) imitating context choices. | Accepted |
| D-13 | 2026-10-13 | Requests are **stateless** (one request per chunk, explicit context). When a chunk changes after the following one was analysed, the following chunk becomes **`stale`** and is re-analysed **on demand** (dedicated key), with a visible flag in the sidebar. | Bounded token cost, no context-window overflow, reproducible results; on-demand re-analysis avoids blocking the UI with a slow local model. Resolves Q-02. | Accepted |
| D-14 | 2026-10-13 | Synchronized scrolling is **per chunk**: each chunk occupies in both panes the height of the longer of its two versions (original / corrected), computed dynamically at render time (not fixed a priori), so paragraphs stay aligned. | Line-level sync breaks as soon as a correction changes the text length; fixed heights would truncate or waste space. | Accepted |
| D-15 | 2026-10-13 | **One widget per chunk** in both main panes. No visible borders on chunks; only the chunk currently under review gets a **slightly different background tint** (chosen over a left bar: it does not change the layout and stays unobtrusive). Spacing between chunks = one blank line, like normal paragraphs. | Chunk widgets give natural targets for navigation, sidebar sync and per-chunk height alignment (D-14); text must still read as a continuous document. | Accepted |
| D-16 | 2026-10-13 | The source text is displayed **as raw text, never interpreted** (no Markdown/LaTeX rendering, no Textual markup), through a single format-aware render function in `ui/` (format → renderer registry). Today every format maps to "literal text"; syntax highlighting can be added later per format without touching the rest. | Proofreading works on the raw characters: rendering would hide symbols (`**`, `\emph{}`) and break the mapping between suggestions and positions. A single entry point mirrors the `{format_rules}` design (D-11). | Accepted |
| D-17 | 2026-10-13 | **Sequential anchoring:** suggestions are anchored in order, each search starting after the previous match (cursor). The prompt asks for suggestions in order of appearance. Fallbacks: unique match → use it; several matches → first one after the cursor; none after the cursor → search from the start; still none → fuzzy; else discard. No `occurrence` field for now. | Solves most ambiguous spans (Q-05) without asking the LLM for counts it may get wrong; order compliance becomes another measurable property. | Accepted (to validate experimentally) |
| D-18 | 2026-10-13 | **Explanation depth by category:** `semantic` and `clarity` suggestions get a deeper explanation (2-3 sentences, example not mandatory); all other categories (grammar, spelling, punctuation, …) keep one short sentence. No separate `example` field. Prompt v0.3 (semantic), extended to clarity in v0.4, rule 9. | Grammar errors are self-evident and a long text would slow reading and generation; semantic errors need reasoning to be understood and accepted by the user. Resolves Q-01. | Accepted |
| D-19 | 2026-10-13 | The LLM returns **only fragments** (`original`, `replacement`), never the full chunk text. The full text is held by the software. | Fewer output tokens (faster, cheaper, especially on local models); no risk of the model silently altering untouched parts of the chunk. | Accepted |

| D-20 | 2026-10-13 | **Source internally, rendered on screen.** All internal processing (chunking, LLM requests, anchoring, replacements, saving) works on the raw source. The two main panes show a **rendered view** derived from the source according to the format (e.g. Markdown `**word**` shown as bold *word*). The renderer must keep a **position map** (source offset → displayed offset) so that highlights computed on the source land on the right displayed characters. Phased: phase 1 = literal renderer (D-16) to get the core loop working; phase 2 = format renderers (Markdown first; LaTeX approximated, math shown as source). Textual markup is always neutralised (C-01). | Readability close to the final document, without giving up exact positions; display is a pure function of the source, so it never affects LLM or data. Supersedes the display part of D-16; resolves Q-06. | Accepted |
| D-21 | 2026-10-15 | **Configuration:** settings (provider, model, `base_url`, `num_ctx`, temperature, seed, `max_suggestions`, timeouts, retries) in a **TOML config file**; CLI options override it. API keys only from **environment variables**, never in the repo or in run logs. | Standard layering (defaults < file < CLI); reproducible experiments from a versionable file; no secrets in git. | Accepted |
| D-22 | 2026-10-15 | **Experiment logging (`runs/`):** one record per LLM call (JSONL), with: timestamp, provider/model, prompt version, parameters, input (context + target), raw output, parsed result or error, number of retries, latency, token counts if available, anchoring outcome of each suggestion. | Data for every thesis metric collected from the very first test; raw output kept so metrics can be recomputed later. | Accepted |
| D-23 | 2026-10-15 | **Local model policy:** start with a 7–8B model fully in VRAM; a 12–14B model as quality comparison. Exact models chosen from the Ollama library at setup time and recorded in the log. | Fits RTX 4060 Laptop (8 GB); gives a size-vs-quality comparison for the thesis. Resolves the policy part of Q-04. | Accepted |
| D-24 | 2026-10-15 | **Provider interface:** a single entry point `analyze(context, target) -> AnalysisResult` that `core/` and `ui/` call without knowing the provider. First implementation: OpenAI-compatible client (Ollama, ChatGPT). | Adding a non-compatible provider = adding one adapter; no change elsewhere. Resolves Q-08. | Accepted |
| D-25 | 2026-10-15 | **Error handling in `llm/`:** server unreachable / model missing → clear message, no traceback; request timeout (configurable); invalid or incoherent JSON → retry (1-2 times, configurable) then chunk state `error` with manual retry key; estimate prompt length before sending and warn if it exceeds `num_ctx`. All failures logged in `runs/`. | Failures are expected with small local models; they must be visible, recoverable and measurable. Resolves Q-07. | Accepted |
| D-26 | 2026-10-15 | **Chunking within a length interval `[min, max]`, cut only at natural boundaries.** A chunk is made of whole paragraphs; consecutive short paragraphs are merged until `min` is reached (without exceeding `max`); a paragraph longer than `max` is split at sentence boundaries (fallback: `;`/`:`; last resort: word boundary, never inside a word). Headings are never split; code blocks are not sent to the LLM. Length measured in words (model-independent), converted to an approximate token count for the `num_ctx` check. Sentence splitting delegated to a multilingual library (e.g. pySBD, NLTK punkt) to handle abbreviations, decimals, "et al.". Initial interval to be fixed after a first experiment (Q-03). | Arbitrary cuts break sentences and context; boundaries keep chunks meaningful. Literature suggests a precision/recall trade-off with length, so the interval is a tunable parameter, not a constant. | Accepted (values TBD) |
| D-27 | 2026-10-26 | **Thinking disabled by default**, exposed as a configuration option (`think = false`). Thinking ON vs OFF kept as a possible evaluation dimension (does reasoning reduce invented errors / over-correction enough to justify ≈ 4× latency?). | First measurement: same correctness on a simple input at ≈ 4× cost; at ~33 tok/s that would mean ~30 s per chunk. | Accepted |
| D-28 | 2026-10-26 | **Native Ollama API for local models**, via an Ollama-specific adapter behind the D-24 interface; an OpenAI adapter will be added for ChatGPT. Context size (`num_ctx`), thinking (`think=false`) and the output JSON schema are then passed **per request from our TOML config**, so no Modelfile or server-wide variable is needed (resolves 2.6). | The three settings we need are first-class in the native API (`options.num_ctx`, `think`, `format` with a JSON schema), while the OpenAI-compatible endpoint has no context-size parameter and unclear thinking control. D-24 makes a second adapter cheap. Partially revises D-02 (single OpenAI-compatible client). Sources: S-05, S-06, S-07, S-08. | Accepted (2026-10-26) |
| D-29 | 2026-10-29 | **Configuration split into generic keys and per-provider sub-sections.** `[llm]` holds provider-neutral settings (provider, temperature, seed, presence_penalty, `reasoning`, timeout, retries); `[llm.<provider>]` holds what only that provider has (Ollama: host, model, `num_ctx`; OpenAI later: model, name of the API-key env variable). `[document]` and `[prompt]` are provider-independent. Each adapter translates generic keys into its API (e.g. `reasoning` → `think` for Ollama). | Switching provider = changing one key; the rest of the app never sees provider-specific names; all translation lives in one place. Refines D-21 and D-24 (raised by Luca). | Accepted |
| D-30 | 2026-12-07 | **All prompt text lives in `prompts/`; code contains only logic (single source of truth).** The per-format readable name (`{doc_format}`) and rules (`{format_rules}`) move from a Python dictionary (duplicating the table in `prompt.md`) to a data file, `prompts/formats.toml`, read by `llm/prompt.py`; `prompt.md` points to it instead of repeating the table. Rejected alternatives: (A) dictionary in code + table in docs kept aligned by hand — the text exists twice and can diverge; (B) parsing the Markdown table of `prompt.md` — fragile (depends on human-oriented formatting) and mixes documentation with data. | One copy of every piece of prompt text; adding a format = editing a data file, no code change (strengthens D-11); TOML literal strings keep LaTeX backslashes without escaping; reuses `load_config`. Raised by Luca. | Accepted |
| D-31 | 2026-12-07 | **Adapters return a provider-neutral `LLMReply`** (`content` = raw answer text, `thinking`, `metrics` = prompt/output tokens and load/prompt/output/total seconds) instead of the provider's own response object; the JSON schema of the answer is passed to the adapter as a parameter. Revises the "return the response unchanged" choice of step 3.6. | Without it, `analyze()` would need provider-specific code to read the text (`response.message.content` is Ollama's shape) and the figures for the run logs; the same schema serves every provider. | Accepted |
| D-32 | 2026-12-07 | **Retry policy:** an answer is retried (up to `max_retries`) if it fails Pydantic validation or the coherence checks (`has_errors` vs list, more than `max_suggestions`, empty `original`). The first attempt uses the configured settings (temperature 0, seed); **retries use `retry_temperature` (0.3) and seed + attempt − 1**. All replies and the reason of every failed attempt are kept (`Analysis.replies`, `Analysis.problems`) for the run logs (D-22). | At temperature 0 decoding is greedy: repeating an identical request returns the identical answer, so a retry must change the sampling. The first attempt stays deterministic, preserving reproducibility; retries are recorded and measurable (retry rate per model). | Accepted |
| D-33 | 2026-12-07 | **Anchoring implemented in `core/anchor.py`** (not in `llm/`): it works on the chunk text and the validated suggestions, with no knowledge of the model or provider. Outcomes: `exact` (unique occurrence), `sequential` (several occurrences → first after the cursor, D-17), `out_of_order` (only before the cursor), `fuzzy` (no exact occurrence; best window of the same length with `difflib` similarity ≥ `fuzzy_threshold`, default 0.85, configurable in `[anchoring]`), `not_found`. The cursor never moves backwards. A unique match is `exact` even if it breaks the order, so **order compliance is measured separately** (positions not increasing). | Anchoring is text processing: it belongs to the core, is reused by the UI (highlighting, replacement) and by the evaluation scripts (anchoring rate per model), and is a pure function → unit-testable. | Accepted |
| D-34 | 2026-12-08 | **Run logging (implements D-22)** in a new package `evaluation/` (`runlog.py`): `RunLogger` appends **one self-contained JSON record per analyzed chunk** to `runs/<date>_<time>_<label>.jsonl`. Each record holds: run name, **git commit (with `-dirty` if uncommitted changes)**, prompt version **and a hash of the prompt files** (`system.txt`, `user.txt`, `formats.toml`), the full configuration, the input (context, target), **every attempt** (raw content, thinking, metrics), the problems of failed attempts, the validated result, the anchoring outcome of each suggestion, the error if any. `AnalysisError` now carries replies and problems so that failed analyses are logged too. | Metrics must be computable afterwards from the files alone, and every number in the thesis must be traceable to the exact code, prompt and settings that produced it. The prompt hash catches prompt edits made without bumping the version; the `-dirty` flag marks runs made with uncommitted code. | Accepted |
| D-35 | 2026-12-08 | **Chunking implemented (D-26) in `core/chunking.py`.** `chunk_document(source, min_words, max_words)` → list of `Chunk(id, kind, start, end, text)` with `source[start:end] == text`, in order, non-overlapping, only whitespace outside chunks (invariant checked by the tests). Fenced code blocks become `kind="code"` chunks (shown, never sent). Long paragraphs are split by a **small rule-based sentence splitter** (sentence end = `.!?` + whitespace + capital/digit/quote/markup; a list of English abbreviations such as *e.g., Fig., et al., Sec.* and single initials is protected; decimals are safe), then `;`/`:`, then word boundaries. Provisional interval in `[chunking]`: **min 40, max 200 words** (until Q-03). | No extra dependency and fully testable; the splitter is isolated in one function (`split_sentences`) so a library (pySBD, NLTK) can replace it if needed. Positions in the source are what the UI and the correction step need to apply changes back to the document. | Accepted |
| D-36 | 2026-12-08 | **Chunking stays rule-based (option A); an LLM is not used to segment the document.** Considered (raised by Luca): (B) let the LLM split the whole document; (C) hybrid — rules everywhere, LLM only to find sentence ends in paragraphs longer than `max`, with verification (pieces must rebuild the paragraph exactly) and fallback to the rules; (D) an experiment comparing rules vs LLM segmentation. B rejected; C kept as a possible extension (Q-12); D possible thesis experiment. | (1) Context limits: a whole document does not fit (4096 tokens, ≈ 800 already used by the prompt), so it would need chunking before LLM chunking. (2) The LLM cannot return boundaries reliably: re-copying the text is slow and can alter it; character offsets are unreliable (D-06); first-words markers need anchoring again — every option needs deterministic verification anyway. (3) Chunk length is the controlled variable of Q-03: it must be deterministic and model-independent. Rule weaknesses only matter for paragraphs longer than `max`. | Accepted |
| D-37 | 2026-12-08 | **Document model (`core/document.py`).** The original text is never modified; the corrected text is recomputed from the decisions. Chunk states: `pending → analyzing → clean | has_suggestions → reviewed`, plus `error`, `skipped` (code) and a separate **`stale` flag**. Suggestion states: `pending → accepted | rejected | edited`, plus `unanchored` (kept for statistics, never applicable). Decisions: **multi-level undo** (stack) **and revert of any decided suggestion**. **Stale propagates one step at a time**, only when a chunk's text really changes, and only to the next *analyzed* text chunk. A re-analysis replaces the chunk's suggestions (decisions kept for identical ones: D-38). **Effective edit (idea by Luca):** each suggestion is reduced to the whole words that really change (common beginning/end removed, down to word boundaries in both texts); two suggestions **conflict only if their effective edits touch**; a pending suggestion that conflicts with an applied one is **blocked, not discarded** (option a). **Saving:** a new file next to the original, `thesis.md → thesis.corrected.md` (option a). | Immutable original + recomputation makes undo/revert trivial and safe. Effective edits remove false conflicts caused by the model's over-long spans (e.g. two suggestions sharing an unchanged word) while keeping every real one visible to the user. Word granularity was required: at character level, edits to different parts of the same word ("shows" → "show" and "shows" → "indicates") did not overlap and could be combined into an unintended word. | Accepted |
| D-38 | 2026-12-08 | **A re-analysis keeps the decisions of suggestions that come back identical** (same original, replacement and position in the chunk): accepted/rejected/edited states are restored, new suggestions arrive `pending`, disappeared ones are removed and, if they were applied, returned by `set_analysis()` so the UI can warn that the chunk text changed. Restored decisions are not pushed on the undo stack (they are not new user actions); undo entries of the replaced suggestions are dropped (revert remains available). Refines D-37, where a re-analysis dropped all decisions of the chunk. | With temperature 0 a re-analysis after a small context change usually returns the same suggestions: dropping the decisions would force the user to redo identical work (even re-rejecting suggestions). Only what really changed needs a new decision. | Accepted |

---

## 2. Open questions

- ~~**Q-01 — `explanation` field**~~ → resolved by D-18 (deeper explanation for semantic and clarity suggestions).
- ~~**Q-02 — Context for chunk N**~~ → resolved by D-12 and D-13 (context = current version of N-1 with accepted changes only; `stale` + on-demand re-analysis).
- **Q-03 — Chunk length:** choose the `[min, max]` interval of D-26 experimentally. Plan: same corpus with injected errors, chunk sizes of e.g. 1, 3, 5, 10, 15, 30 sentences; measure precision, recall, F0.5, over-correction rate, anchoring rate, latency; for each local model. Expected: precision ↑ and recall ↓ as length grows (see §7 references), so an optimum should exist.
- **Q-04 — Local model choice:** policy fixed by D-23. Candidates (Ollama library, Oct 2026): **`qwen3.5:9b`** (~6.6 GB Q4, 201 languages, reasoning off by default in the small series) as primary; **`gemma4:e4b`** (Q4_K_M 6.6 GB / QAT 6.1 GB, different family) as second small model; **`gemma4:12b-it-qat`** (7.2 GB, likely partial CPU offload) as larger comparison; `qwen3.5:4b` (3.4 GB) as fallback if the 9B does not fit fully in VRAM. Newer families (qwen3.6/3.8, llama4, mistral-large/medium) have no variants that fit 8 GB. Exact tags and measurements to be recorded after setup. Sources: S-01 – S-04.
- ~~**Q-07 — Error handling**~~ → resolved by D-25.
- ~~**Q-08 — Provider interface**~~ → resolved by D-24.
- **Q-12 — Hybrid chunking (option C of D-36):** use the LLM only to locate sentence ends in paragraphs longer than `max_words`, verify that the pieces rebuild the paragraph exactly, fall back to the rules otherwise. To reconsider if the rules prove weak on real texts (e.g. non-English, LaTeX); could also become a small comparative experiment (option D).
- **Q-11 — Sentence splitting for non-English text:** the abbreviation list of `split_sentences` is English-only; with `--lang` other than English, long paragraphs may be split after an abbreviation. Options when needed: per-language abbreviation lists, or a multilingual library (pySBD). Only affects paragraphs longer than `max_words`.
- **Q-10 — Output schema written twice:** as text in `prompts/system.txt` (OUTPUT SCHEMA, recommended by S-09) and as code in `llm/schema.py` (Pydantic, used to constrain and validate). Allowed values (categories, severities) must be kept aligned by hand for now; option: generate the schema text in the prompt from `schema.py`.
- **Q-09 — Where format and language come from at runtime (with C-03):** precedence for the format: `--format` → file extension → `config/default.toml`; for the language: `--lang` → `config/default.toml` (no reliable detection from the file). CLI values override the in-memory `config` dict, never the TOML file. Also: today `main.py` (extension) and `llm/` (`default.toml`) use two different sources for the format → to be unified into the single `config` dict. Proposal, to confirm when implementing C-03.
- ~~**Q-06 — Source view vs. rendered view**~~ → resolved by D-20 (source internally, rendered on screen, phased).
- ~~**Q-05 — Ambiguous spans**~~ → resolved by D-17 (sequential anchoring); `occurrence` field kept as a fallback idea if experiments show it is needed.

---

## 3. Pending code changes

| ID | Change | Owner | Status |
|---|---|---|---|
| C-01 | `Static` widgets in `main.py` parse Rich/Textual markup: user text containing `[...]` may render wrongly or raise a markup error. User text must be displayed literally, via the single render function of D-16 (`ui/render.py`, solution provided in session 2). | Luca | Done (2026-10-22): `ui/render.py` added; `AppHome` receives `doc_format` (derived from the file extension, default `md`); header and source text split into two widgets |
| C-02 | Restructure the project into `core/`, `llm/`, `ui/` (D-07). | Luca | Done (2026-10-20): empty packages `core/`, `llm/`, `ui/` + `config/`, `tests/`; logic still in `main.py`, to be moved step by step |
| C-03 | CLI: add `--format` (e.g. `md`, `txt`, later `tex`) and `--lang` options; their values feed the prompt (D-11). | Luca | To do |
| C-04 | Add `docs/thesis_log.md` and `prompts/` to the repository so they are versioned with the code. | Luca | Done |
| C-05 | Pin `pydantic` explicitly in `requirements.txt` when it is imported directly (step 4). | Luca | Done (2026-12-07): `pydantic==2.14.1` |
| C-07 | Add `pytest` (with its version) to the dependencies — test-only tool. | Luca | Done (2026-12-08): `pytest==9.2.0` |
| C-08 | UI side of D-37: stale icon in the sidebar and counters in the status bar (`Document.summary()`); key `R` re-analyzes all stale chunks top-down; warning on save/quit if chunks are stale or suggestions still pending (`[r] re-analyze · [s] save anyway · [c] cancel`), never blocking. | — | To do (UI) |
| C-06 | Handle provider/connection failures in `analyze()` (server down, model missing, timeout) with a clear message instead of a traceback (D-25). | Luca | To do |

---

## 4. Environment

- **Laptop:** MSI Katana 15 B13VFK — Intel Core i7 13th gen, NVIDIA GeForce RTX 4060 Laptop (Max-Q, 8 GB VRAM expected), 16 GB RAM DDR5-5600.
- **GPU check (2026-10-22, `nvidia-smi`):** RTX 4060 Laptop, **8188 MiB VRAM** (8 GB confirmed), NVIDIA driver 595.99.02, CUDA 13.2, power cap reported as **45 W** on 2026-10-22 and **80 W** on 2026-10-26 (the limit depends on the laptop power mode / AC vs battery) → **all latency measurements must be taken with the same power mode, on AC power**, and the mode recorded. Idle VRAM use ≈ 13 MiB (desktop on iGPU).
- **Implication:** 7–9B models at 4-bit quantization fit entirely in VRAM; ~12–14B models need partial CPU offload (slower).
- **Model 1 — `qwen3.5:9b` (pulled 2026-10-26):** architecture `qwen35`, 9.0B parameters, **Q4_K_M**, native context 262,144 tokens, requires Ollama ≥ 0.30.0, Apache 2.0. Download: 5.6 GB weights + 0.92 GB vision projector (CLIP, 456M params). Capabilities: completion, vision, tools, **thinking (default ON in the Ollama packaging)**. Default sampling in the Modelfile: temperature 1, top_k 20, top_p 0.95, **presence_penalty 1.5** → our requests must override temperature (0), disable thinking, and test presence_penalty = 0 (a penalty on already-seen tokens may hurt verbatim copying of `original`).
- **First CLI test — `qwen3.5:9b`, thinking OFF (2026-10-26):** free-form request "Correct the grammar of this sentence and list the errors: The experiments was conducted on three dataset." (2 real errors). Both errors found and corrected (*was→were*, *dataset→datasets*), **plus one invented error** (claimed a missing final period that was present) and an unrequested alternative rewrite. Output 305 tokens, very verbose. Timing: prompt eval 31 tok @ 207 tok/s; **generation 30.5 tok/s**; total 10.4 s. Takeaways: (1) even on a trivial input the model over-reports → confirms the need for `has_errors`, a suggestion cap, and software-side anchoring/validation; (2) at ~30 tok/s a JSON answer of ~200–300 tokens costs ~7–10 s per chunk → LLM calls must be asynchronous in the UI.
- **VRAM check — `qwen3.5:9b` loaded, context 4096 (2026-10-26):** `ollama ps` → size 5.6 GB, **PROCESSOR 100% GPU**, runner llamacpp; `nvidia-smi` → **6366 / 8188 MiB** used (llama-server 6346 MiB). ≈1.8 GB VRAM headroom left for a larger context window.
- **Thinking OFF vs ON — `qwen3.5:9b`, same request, new session each, AC power (2026-10-26):**

  | Mode | Output tokens | Total time | Gen. rate | Errors found | Invented errors | VRAM |
  |---|---|---|---|---|---|---|
  | thinking OFF | 237 | 7.5 s | 34.2 tok/s | 2/2 | 0 | 6370 MiB |
  | thinking ON | 1012 (≈ 800 of reasoning) | 30.9 s | 33.1 tok/s | 2/2 | 0 | 6370 MiB |

  Same quality on this input, **≈ 4× tokens and time** with thinking; generation rate and VRAM unchanged (cost = more tokens, not slower tokens). The earlier thinking-OFF run on the same sentence had invented an error (missing period) while this one did not → with default sampling (temperature 1) results **vary between runs**: temperature 0, fixed seed and repeated runs are required for evaluation.
- **Ollama context window:** default 4096 tokens. The OpenAI-compatible endpoint has no context-size parameter: set it server-wide with `OLLAMA_CONTEXT_LENGTH` or per model with a Modelfile (`PARAMETER num_ctx`) + `ollama create`. The native API accepts `options.num_ctx`. Relevant for D-25 (silent truncation).
- **Ollama OpenAI-compatible endpoint:** `http://localhost:11434/v1/`, API key required by the client but ignored; supports `temperature`, `seed`, `response_format` (JSON mode).

---

## 5. Thesis material (candidate content)

Notes that can become sections of the thesis.

- **Related tools:** aspell (interactive spell checking UX), Overleaf (review/track changes), latex-checker (LLM-based, prompt used as inspiration).
- **Design rationale for the output format:** comparison of three localization strategies — character offsets vs. full rewrite + diff vs. verbatim span + software anchoring (D-06). Good candidate for a design-choices section with pros/cons table.
- **Robustness of LLM output:** schema validation, consistency check via `has_errors`, anchoring failure rate as a metric per model.
- **Context management:** stateless per-chunk requests vs. a conversation that grows (token cost, context window limits on local models, reproducibility).
- **Anchoring rate (metric):** for every suggestion, record the outcome of locating `original` in the chunk — `exact`, `fuzzy`, `ambiguous`, `not_found`. Aggregated per model (and per prompt version), it measures how reliably each LLM follows the "verbatim" instruction. A suggestion that cannot be anchored is lost for the user even if it was correct, so this is a usability metric, not only a formatting one. Related metric: **schema consistency rate** (valid JSON + coherent `has_errors` flag).
- **Context leakage rate (metric):** share of suggestions that target text found only in `<context>` (or that copy its deliberate errors). Measures compliance with D-12.
- **Order compliance (metric):** share of responses whose suggestions are listed in order of appearance (needed by D-17).
- **Why anchoring is done in software:** the LLM only returns text; it cannot see or edit the document as held by the application. The software must map each suggestion to a position (for highlighting, navigation and replacement) and must not trust the model output blindly.
- **Evaluation plan (to define):** synthetic test texts with injected errors; metrics: precision/recall of detected errors, anchoring success rate, over-correction rate (changes to correct text), latency per chunk, effect of chunk length.
- **Software engineering:** layered architecture (D-07), UI independence, testability.
- **Effective edits and conflict detection (D-37):** the model's spans are longer than needed (rule 6 not always followed); reducing each suggestion to the words that really change removes false conflicts and gives precise highlights. Possible metric: ratio between span length returned by the model and effective edit length (compliance with "as short as possible").
- **Division of labour between the LLM and deterministic code (candidate discussion section; raised by Luca).** Natural question for the thesis: *if an LLM is available, why not use it for most of the pipeline?* The design answers with a consistent principle: **the LLM is used only for what requires language judgment (detecting and correcting errors, explaining them); everything structural, positional or bookkeeping is done by deterministic code**, and the code also verifies the LLM's output. Decisions that apply it: chunk IDs managed by the software (D-04); positions computed by anchoring, not by the model (D-06, D-17, D-33); placeholders filled by code, format rules from data (D-30); schema validation, coherence checks and retries (D-32); chunking by rules (D-36). Criteria behind each choice: **reproducibility** (needed for the evaluation), **cost/latency** (generation dominates: ~40 tok/s locally), **context limits**, **verifiability** (an LLM output must be checked by code anyway), **controllability of experimental variables** (chunk length, Q-03). Possible counter-examples / future work: hybrid chunking (Q-12), comparative experiment (D-36 option D).
- **Separation of code and data in prompt engineering:** every piece of text sent to the model (system/user templates, per-format rules) lives in versioned files under `prompts/`, the code only assembles it (D-30); placeholders filled by exact string replacement because the prompt contains a literal JSON schema. Supports reproducibility: each experiment can record exactly which prompt files/version produced it.
- **Configuration design:** layered TOML configuration with provider-neutral keys and per-provider sub-sections, translated by adapters (D-21, D-29); adapter pattern for LLM providers (D-24, D-28). Diagram: `step3_llm_flow.png` (kept outside the repo for now).

---

## 6. Session history

### 2026-10-12 — Session 1
- Reviewed repository skeleton (`main.py`: Textual layout with two panes + bottom area, CLI parsing for `.txt`/`.md`).
- Agreed on: Ollama, local-first, software-managed chunk IDs, `has_errors` flag, verbatim span strategy, layered architecture, aspell-style commands, chunk sidebar, synchronized scrolling.
- Identified C-01 (markup issue) — Luca to implement after explanation.
- Drafted prompt v0 (`prompts/prompt.md`).

### 2026-10-13 — Session 2
- Decided: format and language from CLI injected into the prompt (D-11); previous chunk as strictly read-only context (D-12); stateless requests, `stale` state with on-demand re-analysis (D-13); per-chunk synchronized scrolling using the taller version (D-14).
- Clarified why anchoring is a software responsibility; defined the anchoring rate metric.
- Prompt updated to v0.1 (context rules, per-format rules block), then v0.2 (suggestions in order of appearance).
- C-01 (markup) explained with examples; implementation pending (Luca).
- Next step agreed: build the `llm/` layer in isolation (no UI).
- Later in the session: raw-text display through a format-aware render function (D-16); chunk widgets with light, layout-neutral highlight (D-15); sequential anchoring proposal (D-17); Q-01 options listed; new metrics (context leakage, order compliance). Log and prompt moved to the repository (C-04).
- Render function for raw text defined (D-16, `ui/render.py`); background tint for the active chunk (D-15); explanation depth by category, prompt v0.3 (D-18); LLM returns fragments only (D-19). Q-01 and Q-05 closed.
- Clarified that Textual markup is an app-internal syntax, not document formatting; opened Q-06 (source vs. rendered view). Errors highlighted via background colour.
- Q-06 resolved: source internally, rendered view on screen with position map, phased (D-20). Longer explanation extended to `clarity` (prompt v0.4).

### 2026-10-15 — Session 3
- Agreed on the three prerequisites for `llm/`: configuration (D-21), experiment logging (D-22), local model policy (D-23).
- Opened and closed Q-07 (error handling, D-25) and Q-08 (provider interface, D-24).
- Chunking strategy: length interval + natural boundaries (D-26); experiment plan for Q-03; first literature review on input length (§7).

### 2026-10-20 — Session 4 (implementation starts)
- Implementation roadmap agreed: step 0 repo setup → step 1 C-01 → step 2 Ollama → steps 3-6 `llm/` (first call, validation, anchoring, run logging) → `core/` → `ui/`.
- Step 0 done: virtual environment (`.venv`), `.gitignore` (venv, caches, `.env` for secrets, `runs/`, `config/local.toml`), package skeleton (C-02).
- Workflow: one concern per commit (Conventional Commits); code reviewed before committing.
- 2026-10-22 — C-01 bug reproduced: inserting `Press [red] to start and close with [/b].` in the sample text makes the app crash at layout time with `MarkupError: closing tag '[/b]' does not match any open tag` (Textual 8.2.5, Python 3.14). Evidence of why user text must never be parsed as markup ("before" for the thesis).
- 2026-10-22 — C-01 fixed and verified: the same line, plus `[1]`, `[/b]` and a Markdown link, are shown literally with no crash, for the built-in sample (md), a `.md` file and a `.txt` file ("after" screenshots).
- Evidence stored in `docs/figures/` (`c01_before_markup_error.txt`, `c01_after_literal_text.png`). Naming convention for all figures: `<decision/change id>_<short description>`.

### 2026-10-26 — Session 5 (Ollama setup)
- Step 2 done: Ollama installed as a system service; `qwen3.5:9b` chosen and tested from the CLI (thinking ON vs OFF, VRAM check, power-mode note) — data in §4.
- D-27 (thinking off by default) and D-28 (native Ollama API, context size and thinking per request from our config) accepted; technical sources S-01 – S-09 recorded (§7).

### 2026-10-29 — Session 6 (step 3: configuration and templates)
- `ollama` Python client 0.6.3 added to `requirements.txt` (pydantic arrives as its dependency; to be pinned explicitly when used directly in step 4).
- `config/default.toml` created; structure revised after Luca's question on provider independence → D-29 (generic keys + `[llm.<provider>]` sub-sections, translation in the adapter).
- `prompts/system.txt` and `prompts/user.txt` extracted from `prompt.md` (verified identical to the documented blocks); `prompt.md` states which files the code uses and the rule to keep them aligned.
- `llm/config.py` — `load_config()` (tomllib, binary mode, `str | Path`, docstrings) done and tested.

### 2026-12-07 — Session 7 (step 3.5: prompt construction)
- Architecture diagram of step 3 produced (`step3_llm_flow.png` + Graphviz source `.dot`): who calls whom and in which order; `scripts/try_llm.py` orchestrates, only `llm/ollama_adapter.py` talks to Ollama. **Not added to the repo yet** (to be revisited when explaining the whole architecture).
- `llm/prompt.py` skeleton (TODO-driven): template location from `__file__`, `fill_placeholders()`, `build_messages()`.
- While filling the per-format tables, Luca noticed the text was duplicated between code and `prompt.md` → D-30: `prompts/formats.toml` (TOML literal strings, verified identical to the former table), `prompt.md` points to it.
- `llm/prompt.py` completed: `fill_placeholders()` (exact replacement of `{name}`, values converted with `str()`), `build_messages()` in four steps — D1 read templates (`Path.read_text`, UTF-8), D2 collect values from `config` and `formats.toml`, D3 fill templates, D4 return `[{"role": "system", ...}, {"role": "user", ...}]`.
- Verified: full messages correct for `md`; **no leftover placeholders** (regex `\{[a-z_]+\}` on both messages → `[]`); switching `format` to `tex` in the in-memory config yields `Format: LaTeX` and the LaTeX rules with single backslashes.
- Open point Q-09 recorded (runtime source of format/language, to settle with C-03).
- `llm/ollama_adapter.py` written: `chat_ollama(config, messages)` reads `[llm]` + `[llm.ollama]`, creates `Client(host, timeout)`, translates `timeout_s → timeout` and `reasoning → think`, builds `options` (temperature, seed, presence_penalty, num_ctx), calls `chat(..., format="json")` and returns the raw response.
- **First end-to-end call** (prompt v0.4, `qwen3.5:9b`, temperature 0, seed 42, presence_penalty 0, think off, num_ctx 4096; example of `prompt.md`: context with 1 deliberate error, target with 5 errors): valid JSON, `has_errors: true`, **5/5 errors found, in order of appearance**; **all 5 `original` are exact and unique substrings of the target** (checked programmatically); **context error not reported**; `message.thinking` = `None` (think=False effective). Minor deviations: spans longer than minimal (e.g. "The experiments was conducted" instead of "experiments was"); "more faster" labelled `word_choice` instead of `grammar`; explanations one long sentence rather than short. **Prompt = 786 tokens** (system + user with a 2-sentence target) → `num_ctx` 4096 leaves ≈ 3,300 tokens for longer chunks, context and output. Output 392 tokens; total 25.5 s on the first call (model not loaded: cold start).
- **Timing breakdown and reproducibility (same session, model already in VRAM, two consecutive runs):**

  | Case | Run | Load | Prompt (tokens / time) | Output (tokens / time) | Total |
  |---|---|---|---|---|---|
  | 5 errors | 1 | 0.00 s | 786 / 0.24 s | 392 / 10.21 s | 10.47 s |
  | 5 errors | 2 | 0.00 s | 786 / 0.59 s | 392 / 9.66 s | 10.26 s |
  | clean | 1 | 0.00 s | 764 / 0.46 s | 19 / 0.46 s | 0.96 s |
  | clean | 2 | 0.00 s | 764 / 0.55 s | 19 / 0.46 s | 1.05 s |

  Findings: (1) **identical outputs across all three runs** of the error case → temperature 0 + fixed seed make the local setup reproducible; (2) **clean text correctly returns `has_errors: false` with an empty list** (no invented errors); (3) **generation dominates latency** (~38–41 tok/s; prompt reading < 0.6 s): cost grows with the number and length of suggestions, so clean chunks cost ~1 s and the 5-error chunk ~10 s; most output tokens are explanations → shorter explanations would directly reduce latency (prompt tuning candidate); (4) the ~15 s difference on the first call is the cold-start model load (Ollama unloads idle models after a few minutes) → experiments must discard or separate the first call (warm-up).
- `scripts/try_llm.py` (step 3.7): runs both test cases from `config/default.toml` and prints raw answer, `thinking` and the timing breakdown; run with `python -m scripts.try_llm`. Cold-start run confirmed the hypothesis: **load 12.72 s** (prompt 0.78 s, output 392 tok in 9.87 s, total 23.41 s); outputs again identical to previous runs (4th identical run). **Step 3 closed.**

### 2026-12-07 — Session 7, continued (step 4: validation)
- `llm/schema.py`: Pydantic models `Suggestion` (category and severity as `Literal` = allowed values only) and `AnalysisResult`; dataclass `LLMReply` (D-31).
- `llm/ollama_adapter.py`: receives the JSON schema (`format=schema`, constrained output) and returns an `LLMReply` with normalized metrics.
- `llm/analyze.py`: `analyze(config, context, target)` — the single entry point (D-24): picks the adapter from `provider` (`ADAPTERS` table), builds messages, validates with `model_validate_json`, runs `check_coherence()`, retries with the D-32 policy, returns `Analysis(result, attempts, replies, problems)` or raises `AnalysisError`.
- Logic verified offline with a fake adapter: success at first attempt; invalid category → retry succeeds at attempt 2 with (temperature, seed) = (0.3, 43); non-JSON → retry; incoherent answer ×3 → `AnalysisError` listing the three reasons; unknown provider → `AnalysisError`; caller's config never modified.
- `config/default.toml`: new key `retry_temperature = 0.3`. `scripts/try_llm.py` now goes through `analyze()`.
- **Run through `analyze()` with the schema-constrained output** (`format=` Pydantic JSON schema): both cases valid at the first attempt (`attempts: 1`, no problems), thinking `None`; the error-case answer is **identical to the four unconstrained runs** (constraining the output did not change content at temperature 0). Cold start again ≈ 13 s (load 13.14 s, total 23.65 s); clean case 1.05 s.
- **Ollama stopped** (`systemctl stop ollama`): the library raises Python's built-in `ConnectionError` ("Failed to connect to Ollama…") from `client.chat`; it propagates through `analyze()` as a traceback (not retried — correct, an immediate retry cannot help). → C-06 will catch it and turn it into a clear `AnalysisError` message.
- `pydantic==2.14.1` pinned in `requirements.txt` (C-05).

### 2026-12-07 — Session 7, continued (step 5: anchoring — code written)
- `core/anchor.py`: `find_all()`, `fuzzy_find()`, `anchor_suggestions(chunk, suggestions, fuzzy_threshold)` → list of `Anchor(suggestion, outcome, start, end, score)` (D-33).
- **First unit tests of the project** written (`tests/test_anchor.py`, pytest, 7 tests: every outcome + the real answer of `qwen3.5:9b` on the prompt.md example, 5/5 `exact`); `pytest.ini` sets `pythonpath = .` so that `pytest` finds the `core`/`llm` packages from the repository root (without it, collection fails with an import error).
- `config/default.toml`: new section `[anchoring]` with `fuzzy_threshold = 0.85`. `scripts/try_llm.py` prints the anchor (outcome, score, span) of every suggestion.

### 2026-12-08 — Session 8 (step 5: verified on the laptop)
- `pytest` (9.2.0, Python 3.14.4): **7/7 tests passed** on the laptop; `pytest==9.2.0` added to `requirements.txt` (C-07).
- `python -m scripts.try_llm` with the real model: same answer as in all previous runs; **all 5 suggestions anchored `exact`**, at the same positions as in the unit test ([0:29], [30:46], [48:65], [71:94], [95:109]); clean case unchanged. Cold start again ≈ 13 s (load 13.36 s, total 24.05 s). **Step 5 closed.**
- Step 6 (run logging, D-34): `evaluation/runlog.py` + `tests/test_runlog.py` (3 tests: success record complete, failure record keeps the attempts, one line per call) → **10/10 tests** offline; `scripts/try_llm.py` writes every call to `runs/` (label `smoke`) and prints the log path; `AnalysisError` extended with `replies` and `problems`.
- Verified on the laptop: **10/10 tests**; real run written to `runs/2026-12-08_154256_smoke.jsonl` (2 records). Same answer, 5/5 `exact` anchors, cold start ≈ 13 s (load 13.21 s). From now on every experiment produces its data automatically. **Step 6 closed → `llm/` layer (steps 3–6) complete**, except C-06 (connection errors) and the OpenAI adapter.

### 2026-12-08 — Session 8, continued (core: chunking)
- `core/chunking.py` (D-35) + `tests/test_chunking.py` (11 tests: paragraph alone, merging up to min, never above max, sentence split, `;` and word-boundary fallback, code blocks apart and interrupting merges, abbreviations and decimals, empty document) → **21/21 tests**.
- `config/default.toml`: new section `[chunking]` (min 40, max 200 words, provisional).
- `samples/solar_system.md`: the sample text of `main.py` as a file (start of a sample/test corpus). `scripts/show_chunks.py`: prints the chunks of any file, with `--min/--max` overrides. On the sample: 3 chunks of 40, 54, 72 words (the H1 heading is merged with the following paragraph); with min 10 / max 30: 9 chunks, long paragraphs cut only after sentences.
- Verified on the laptop (21/21). **Bug found by running `show_chunks` with min 10 / max 30**: ordered-list numbers (`2.`, `3.`) were taken as sentence ends, so a number stayed at the end of the previous chunk, detached from its item. Fixed (`_is_list_marker`: a dot closing a number at the start of a line is not a sentence end) + regression test → **22/22 tests**. Concrete example of the rule-based limits discussed in D-36: each new edge case needs a new rule, but every rule is testable and deterministic.
- Discussion on letting the LLM do the chunking → D-36 (rules kept), Q-12 (hybrid option C kept for later), new thesis-material theme: division of labour between the LLM and deterministic code.

### 2026-12-08 — Session 8, continued (core: document model)
- Design discussed with Luca: undo freedom (multi-level undo + revert of any suggestion), stale propagation (one step, only on real text changes), overlap handling — Luca proposed reducing suggestions to their real change → effective edits; warning for stale chunks / pending suggestions before saving (UI, C-08). Decisions in D-37.
- `core/document.py` + `tests/test_document.py` (15 tests) → **37/37 tests**. While testing, character-level effective edits proved wrong for two edits inside the same word (they did not conflict) → effective edits work on whole words.
- Re-analysis behaviour discussed with an example (stale chunk re-analyzed → identical suggestions would come back `pending`, forcing the user to decide again) → D-38: decisions of identical suggestions are kept.

---

## 7. References (to read / cite)

Input length and LLM correction quality — starting points for Q-03 and the related-work chapter.

| Ref | Paper | Relevance |
|---|---|---|
| R-01 | Karpo, Chernodub — *Larger Context Window, Fewer Overcorrections: Optimizing Prompts and Batching for Minimal-Edit Grammatical Error Correction*, arXiv:2609.10810 (Sept 2026, preprint). | Closest to our question: more sentences per input (batch sizes 1–120 on BEA-2019) reduce over-correction across LLM families; larger batches favour precision at the cost of recall. Single runs, no variance reported. |
| R-02 | Fang et al. — *Is ChatGPT a Highly Fluent Grammatical Error Correction System? A Comprehensive Evaluation*, arXiv:2304.01746 (2023). | Over-correction / no minimal edits; under-correction grows with sentence length; weak on cross-sentence errors (agreement, coreference, tense) at document level. |
| R-03 | Davis et al. — *Prompting open-source and commercial language models for grammatical error correction of English learner text*, arXiv:2401.07702. | Open-source models vs GPT on GEC; prompt sensitivity; some open models beat GPT-3.5 on minimal-edit benchmarks. Useful for local-model choice and prompt design. |
| R-04 | Levy, Jacoby, Goldberg — *Same Task, More Tokens: the Impact of Input Length on the Reasoning Performance of LLMs*, ACL 2024 (arXiv:2402.14848). | Performance degrades with input length well below the maximum context window. |
| R-05 | *Context Length Alone Hurts LLM Performance Despite Perfect Retrieval*, Findings of EMNLP 2025. | Length itself degrades performance even when the relevant information is available. |
| R-06 | Liu et al. — *Lost in the Middle: How Language Models Use Long Contexts*, TACL 2024. | Information in the middle of long inputs is used less: risk of missed errors mid-chunk. |
| R-07 | Bryant et al. — *Grammatical Error Correction: A Survey of the State of the Art*, Computational Linguistics 49(3), 2023. | Background on GEC, standard metrics (F0.5, ERRANT). |

### Technical sources (setup, models, APIs)

Consulted while making implementation decisions; cite in the methodology / implementation chapters.

| Ref | Source | Used for |
|---|---|---|
| S-01 | *Ollama Qwen (2026): Which Qwen Model Fits 8GB to 64GB?* — https://www.agenticwire.news/article/ollama-qwen (checked against Ollama v0.35.0) | Qwen sizes fitting 8 GB; qwen3.6/3.8 have no small variants (Q-04). |
| S-02 | Unsloth — *Qwen3.5: run locally* — https://unsloth.ai/docs/models/qwen3.5.md | Qwen3.5 small series (0.8B–9B), ~6.5 GB at 4-bit for 9B, 201 languages, 256K context (Q-04). |
| S-03 | Ollama library — *gemma4 tags* — https://ollama.com/library/gemma4/tags | Gemma 4 variants and sizes (e4b, 12b-it-qat) (Q-04). |
| S-04 | *Ollama Models Cheat Sheet by VRAM* — https://computingforgeeks.com/ollama-models-cheat-sheet/ (Oct 2026) | Cross-check of 8 GB recommendations (Q-04). |
| S-05 | Ollama docs — *FAQ* — https://docs.ollama.com/faq | Default context 4096; `OLLAMA_CONTEXT_LENGTH`; `ollama ps` GPU check; Linux install (2.2, 2.5, 2.6). |
| S-06 | Ollama docs — *OpenAI compatibility* — https://docs.ollama.com/api/openai-compatibility | OpenAI-compatible endpoint has no context-size parameter (Modelfile needed) → motivation for D-28. |
| S-07 | OpenClaw docs — *Ollama provider, advanced* — https://docs.openclaw.ai/providers/ollama/advanced.md | `think: false` and `num_ctx` documented for the native `/api/chat`, not for the OpenAI-compatible mode (D-28). |
| S-08 | Ollama docs — *Thinking* — https://docs.ollama.com/capabilities/thinking.md | `think=False` in the Python library / REST; reasoning in `message.thinking`, answer in `message.content`; disabling only "if the model permits it" → verify the `thinking` field (D-27, D-28). |
| S-09 | Ollama docs — *Structured outputs* — https://docs.ollama.com/capabilities/structured-outputs | `format=<JSON schema>` from a Pydantic model, `model_validate_json`; recommends temperature 0 and repeating the schema in the prompt (step 3–4). |

