"""Show how a document is split into chunks (D-26), without calling the LLM.

Run from the repository root:
    python -m scripts.show_chunks samples/solar_system.md
    python -m scripts.show_chunks my_text.md --min 20 --max 80
"""

import argparse
import sys
from pathlib import Path

from core.chunking import chunk_document
from core.lines import LineIndex
from core.options import OptionError, resolve_format
from core.textfile import EncodingError, read_text_file
from llm.config import load_config

REPO_DIR = Path(__file__).resolve().parent.parent
CONFIG_FILE = REPO_DIR / "config" / "default.toml"
FORMATS_FILE = REPO_DIR / "prompts" / "formats.toml"


def main() -> int:
    config = load_config(CONFIG_FILE)["chunking"]
    parser = argparse.ArgumentParser(description="Show the chunks of a document.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--min", type=int, default=config["min_words"], dest="min_words")
    parser.add_argument("--max", type=int, default=config["max_words"], dest="max_words")
    parser.add_argument("--format", help="md, txt or tex (default: from the extension)")
    args = parser.parse_args()

    try:
        doc_format = resolve_format(args.file, args.format, list(load_config(FORMATS_FILE)))
        source, _ = read_text_file(args.file)
    except (OptionError, EncodingError) as error:
        print(f"Error: {error}")
        return 1
    chunks = chunk_document(source, args.min_words, args.max_words, doc_format)
    print(f"{args.file}: {len(chunks)} chunks (min {args.min_words}, max {args.max_words} words)\n")
    lines = LineIndex(source)
    for c in chunks:
        first, last = lines.lines_of(c.start, c.end)
        print(f"===== chunk {c.id} | {c.kind} | {c.words} words | lines {first}-{last} "
              f"| [{c.start}:{c.end}]")
        print(c.text)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
