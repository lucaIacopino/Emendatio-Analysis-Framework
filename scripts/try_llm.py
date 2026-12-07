"""Manual smoke test of the llm/ layer.

Sends the two test cases of prompts/prompt.md through analyze() and prints
the validated result, the number of attempts and the token/timing figures.

Run from the repository root:
    python -m scripts.try_llm
"""

from pathlib import Path

from llm.analyze import AnalysisError, analyze
from llm.config import load_config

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


def main() -> None:
    config = load_config(CONFIG_FILE)
    print(f"model: {config['llm']['ollama']['model']}"
          f" | prompt {config['prompt']['version']}"
          f" | format {config['document']['format']}\n")

    for name, (context, target) in CASES.items():
        print(f"########## {name} ##########")
        try:
            analysis = analyze(config, context, target)
        except AnalysisError as error:
            print(f"FAILED: {error}\n")
            continue

        print(analysis.result.model_dump_json(indent=2))
        print(f"attempts: {analysis.attempts}   problems: {analysis.problems or 'none'}")
        last = analysis.replies[-1]
        print(f"thinking: {last.thinking!r}  (must be None or '')")
        m = last.metrics
        print(f"load {m['load_s']:.2f}s | prompt {m['prompt_tokens']} tok in {m['prompt_s']:.2f}s"
              f" | output {m['output_tokens']} tok in {m['output_s']:.2f}s"
              f" | total {m['total_s']:.2f}s\n")


if __name__ == "__main__":
    main()
