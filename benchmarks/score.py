"""Recount the recorded paired review trial. No model or network access."""
from collections import Counter
from itertools import product
import json
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    methods = ("review", "challenge")
    models = ("H", "S", "O")
    cases = [row["id"] for row in json.loads((root / "pairs.json").read_bytes())]
    rows = json.loads((root / "review-counts.json").read_bytes())
    expected = Counter(product(cases, methods, models, ("good", "bad"), range(1, 4)))
    actual = Counter((r["case"], r["stage"], r["model"], r["label"], r["rep"]) for r in rows)
    if expected != actual:
        raise ValueError("Incomplete or repeated assignments")
    for stage in methods:
        tests = [r for r in rows if r["stage"] == stage]
        good = [r for r in tests if r["label"] == "good"]
        bad = [r for r in tests if r["label"] == "bad"]
        for record in tests:
            if record["correct"] != (record["valid"] and record["alive"] == (record["label"] == "good")):
                raise ValueError("Verdict does not match the labelled proposal")
        report = {
            # An invalid verdict is no accept, whatever its alive flag says.
            "accepted_good": sum(r["valid"] and r["alive"] for r in good),
            "rejected_bad": sum(r["correct"] for r in bad),
            "accepted_bad": sum(r["valid"] and r["alive"] for r in bad),
            "invalid": sum(not r["valid"] for r in tests),
            "each_label": len(good),
        }
        if stage == "challenge":
            report["exact_counterexamples"] = sum(r["exact_proof"] for r in bad)
        print(stage, json.dumps(report))


if __name__ == "__main__":
    main()
