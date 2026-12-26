"""Prompt construction (see prompts/prompt.md, D-11, D-29, D-30).

Builds the provider-independent list of chat messages
[system, user] from the files in prompts/ and the configuration.
All prompt text lives in prompts/; this module only contains the logic.
"""

from pathlib import Path

from llm.config import load_config

# --- A. Where the prompt files live -----------------------------------------
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
FORMATS_FILE = PROMPTS_DIR / "formats.toml"
SYSTEM_TEMPLATE_FILE = PROMPTS_DIR / "system.txt"
USER_TEMPLATE_FILE = PROMPTS_DIR / "user.txt"


# --- C. Placeholder filling -------------------------------------------------
def fill_placeholders(template: str, values: dict) -> str:
    """Replace every {name} in template with values[name] (as text).

    Uses plain string replacement, not str.format(): the system prompt
    contains literal braces in the JSON schema.
    """

    for name, value in values.items():
        template = template.replace(f"{{{name}}}", str(value))
    return template


# --- D. Message construction ------------------------------------------------
def build_messages(config: dict, context: str, target: str) -> list[dict]:
    """Return the chat messages [system, user] for one chunk.

    `context` is the previous chunk (read-only, may be empty);
    `target` is the chunk to review.
    """
    # D1: read the templates (text with {placeholders})
    system_template = SYSTEM_TEMPLATE_FILE.read_text(encoding="utf-8")
    user_template = USER_TEMPLATE_FILE.read_text(encoding="utf-8")

    # D2: values for the system placeholders (config + formats.toml)
    format_code = config["document"]["format"]
    language = config["document"]["language"]
    max_suggestions = config["prompt"]["max_suggestions"]

    formats = load_config(FORMATS_FILE)
    format_entry = formats[format_code]
    doc_format = format_entry["name"]
    # extra_rules: added to one format after the first runs; see prompt_fingerprint
    # in evaluation/runlog.py (D-92)
    extra = format_entry.get("extra_rules", "").strip()
    format_rules = format_entry["rules"] + (f"\n{extra}" if extra else "")

    # D3: fill the placeholders
    system_prompt = fill_placeholders(system_template, {
        "language": language,
        "doc_format": doc_format,
        "format_rules": format_rules,
        "max_suggestions": max_suggestions,
    })
    user_prompt = fill_placeholders(user_template, {
        "previous_chunk_text": context,
        "chunk_text": target,
    })

    # D4: chat messages, in order
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
