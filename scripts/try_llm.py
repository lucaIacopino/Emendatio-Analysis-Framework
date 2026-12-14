"""Manual smoke test of the llm/ layer and of anchoring.

Sends the two test cases of prompts/prompt.md through analyze() and prints
the validated result, where each suggestion is anchored in the target,
the number of attempts and the token/timing figures. Every call is also
written to runs/ (D-22).

Run from the repository root:
    python -m scripts.try_llm                       (provider of config/default.toml)
    python -m scripts.try_llm ollama-openai         (another provider profile, D-55)
    python -m scripts.try_llm gemini MODEL_NAME     (provider and model)
"""

import sys
from pathlib import Path

from core.anchor import anchor_suggestions
from evaluation.runlog import RunLogger
from llm.analyze import AnalysisError, analyze
from llm.config import load_config
from llm.providers import ProviderConfigError, current_profile, select_provider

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


def format_metrics(m: dict) -> str:
    """Tokens and total time for every provider; the phase times only where the
    provider reports them (Ollama's native API does, OpenAI-compatible ones don't)."""
    def seconds(key):
        return f" in {m[key]:.2f}s" if m.get(key) is not None else ""
    parts = [f"prompt {m.get('prompt_tokens')} tok{seconds('prompt_s')}",
             f"output {m.get('output_tokens')} tok{seconds('output_s')}",
             f"total {m.get('total_s', 0):.2f}s"]
    if m.get("load_s") is not None:
        parts.insert(0, f"load {m['load_s']:.2f}s")
    return " | ".join(parts)


def main() -> None:
    config = load_config(CONFIG_FILE)
    provider = sys.argv[1] if len(sys.argv) > 1 else None
    model = sys.argv[2] if len(sys.argv) > 2 else None
    try:
        select_provider(config, provider, model)
    except ProviderConfigError as error:
        sys.exit(f"Error: {error}")
    name, profile = current_profile(config)
    logger = RunLogger(config, label=f"smoke_{name}")
    print(f"provider: {name} ({profile['adapter']}) | model: {profile['model']}"
          f" | prompt {config['prompt']['version']}"
          f" | format {config['document']['format']}\n")

    for name, (context, target) in CASES.items():
        print(f"########## {name} ##########")
        print(f"(waiting for the model, at most {config['llm']['timeout_s']} s per attempt...)",
              flush=True)
        try:
            analysis = analyze(config, context, target)
        except AnalysisError as error:
            logger.log(context, target, error=error, case=name)
            print(f"FAILED: {error}\n")
            continue

        print(analysis.result.model_dump_json(indent=2))
        anchors = anchor_suggestions(target, analysis.result.suggestions,
                                     config["anchoring"]["fuzzy_threshold"])
        logger.log(context, target, analysis=analysis, anchors=anchors, case=name)
        for a in anchors:
            where = f"[{a.start}:{a.end}] {target[a.start:a.end]!r}" if a.start is not None else "-"
            print(f"  anchor {a.outcome:<12} score {a.score:.2f}  {where}")
        print(f"attempts: {analysis.attempts}   problems: {analysis.problems or 'none'}")
        last = analysis.replies[-1]
        print(f"thinking: {last.thinking!r}  (must be None or '')")
        print(format_metrics(last.metrics) + "\n")

    print(f"run log: {logger.path}")


if __name__ == "__main__":
    main()
