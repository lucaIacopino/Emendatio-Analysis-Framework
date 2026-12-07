"""Data structures of the llm/ layer (see prompts/prompt.md, D-05, D-24).

- Suggestion, AnalysisResult: the JSON the model must return. Their JSON
  schema is sent to the provider to constrain the output, and the same
  models validate the answer.
- LLMReply: what every adapter returns, in the same shape for all
  providers (raw text + figures for the experiment logs).
"""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel

# Allowed values: must match the OUTPUT SCHEMA in prompts/system.txt.
Category = Literal[
    "spelling", "grammar", "punctuation", "repetition",
    "word_choice", "clarity", "semantic",
]
Severity = Literal["error", "warning", "style"]


class Suggestion(BaseModel):
    """One proposed correction inside the target chunk."""

    original: str        # exact substring of the target (verbatim, D-06)
    replacement: str     # corrected text for that span
    category: Category
    severity: Severity
    explanation: str


class AnalysisResult(BaseModel):
    """The model's answer for one chunk."""

    has_errors: bool
    suggestions: list[Suggestion]


@dataclass
class LLMReply:
    """Provider-neutral reply returned by every adapter."""

    content: str                  # raw text of the answer (expected: JSON)
    thinking: str | None          # reasoning text, if any (must be empty, D-27)
    metrics: dict = field(default_factory=dict)  # tokens and seconds
