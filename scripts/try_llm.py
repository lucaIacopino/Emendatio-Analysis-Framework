"""Manual smoke test of the llm/ layer (step 3).

Sends the two test cases of prompts/prompt.md to the configured model and
prints the raw answer, the thinking field and the token/timing figures.

Run from the repository root:
    python -m scripts.try_llm
"""

from pathlib import Path

from llm.config import load_config
from llm.ollama_adapter import chat_ollama
from llm.prompt import build_messages

CONFIG_FILE = Path(__file__).resolve().parent.parent / "config" / "default.toml"

# name -> (context, target); taken from the "Example" section of prompt.md
CASES = {
    "WITH ERRORS": (
        "Our approach build on previous work in the field.",
        "The experiments was conducted on three dataset. The results shows that\n"
        "the the proposed method is more faster than the baseline.",
    ),
    "CLEAN": (
        "",
        "The proposed method is faster than the baseline on all three datasets.",
    ),
}


def seconds(nanoseconds: int | None) -> float:
    """Convert an Ollama duration (nanoseconds) to seconds."""
    return (nanoseconds or 0) / 1e9


def main() -> None:
    config = load_config(CONFIG_FILE)
    print(f"model: {config['llm']['ollama']['model']}"
          f" | prompt {config['prompt']['version']}"
          f" | format {config['document']['format']}\n")

    for name, (context, target) in CASES.items():
        messages = build_messages(config, context, target)
        response = chat_ollama(config, messages)

        print(f"########## {name} ##########")
        print(response.message.content)
        print(f"thinking: {response.message.thinking!r}  (must be None or '')")
        print(f"load {seconds(response.load_duration):.2f}s"
              f" | prompt {response.prompt_eval_count} tok"
              f" in {seconds(response.prompt_eval_duration):.2f}s"
              f" | output {response.eval_count} tok"
              f" in {seconds(response.eval_duration):.2f}s"
              f" | total {seconds(response.total_duration):.2f}s\n")


if __name__ == "__main__":
    main()
