"""Offline glossary experiment; reads an exported blind-review and answer key."""
import argparse
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.translation_glossary import apply_glossary


def compare(folder: Path):
    review = json.loads((folder / "blind-review.json").read_text(encoding="utf-8"))
    keys = json.loads((folder / "answer-key.json").read_text(encoding="utf-8"))
    labels = {row["id"]: label for row in keys
              for label, variant in row["variants"].items()
              if variant["method"] == "azure_archive"}
    for row in review:
        baseline = row["variants"][labels[row["id"]]]
        yield {"id": row["id"], "before": baseline,
               "after": apply_glossary(row["arabic"], baseline)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(list(compare(parser.parse_args().folder)), ensure_ascii=False, indent=2))
