"""Replay the independent sourcing prompts against the local selector without network access."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys


TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parent / "server"))
from analyst_model import MODEL_PATH, classify


def cases(name):
    text = (TOOLS / name).read_text(encoding="utf-8")
    return [line.split("\t", 1) for line in text.splitlines() if line and not line.startswith("#")]


def evaluate(path):
    model = json.loads(path.read_text(encoding="utf-8"))
    prompts = cases("analyst-sourcing-holdout.tsv")
    prior = {q.casefold() for name in ("analyst-training.tsv", "analyst-calibration.tsv") for _, q in cases(name)}
    seen = set()
    results = Counter()
    failures = []
    for method, prompt in prompts:
        key = prompt.casefold()
        if method not in model["labels"] or key in prior or key in seen:
            raise ValueError("Invalid or overlapping evaluation prompt")
        seen.add(key)
        selected = classify(prompt, model) or "other"
        if selected == method:
            results["handoff" if selected == "other" else "selected"] += 1
        else:
            results["deferred" if selected == "other" else "wrong"] += 1
            failures.append({"expected": method, "selected": selected, "prompt": prompt})
    return {"version": model["version"], "modelSHA256": sha256(path.read_bytes()).hexdigest(),
            "cases": len(prompts), "passed": results["handoff"] + results["selected"],
            "correctHandoffs": results["handoff"], "correctSelections": results["selected"],
            "abstentions": results["deferred"], "wrongSelections": results["wrong"], "misses": failures}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    print(json.dumps(evaluate(parser.parse_args().model), ensure_ascii=False, indent=2))
