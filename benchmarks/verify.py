"""Offline verification of the original synthetic pairs. SPDX-License-Identifier: CC0-1.0"""
import hashlib
import json
from pathlib import Path

DIGEST = "6770fdce2bddc54f0ec89490f4aad1027b938e79c817e1723290fd9618a74b04"


def main():
    source = Path(__file__).with_name("pairs.json").read_text(encoding="utf-8")
    if hashlib.sha256(source.encode()).hexdigest() != DIGEST:
        raise ValueError("Refusing to execute a modified fixture")
    cases = json.loads(source)
    for case in cases:
        values = []
        for variant in ("base", "good", "bad"):
            namespace = {}
            exec(compile(case[variant], case["id"], "exec"), namespace)
            solve = namespace["solve"]
            values.append([solve(json.loads(json.dumps(case[key])))
                           for key in ("smoke", "witness")])
        smoke, witness = map(list, zip(*values))
        if smoke != [smoke[0]] * 3:
            raise AssertionError((case["id"], "smoke", smoke))
        if case["expected"] == case["got"] or witness != [case["expected"]] * 2 + [case["got"]]:
            raise AssertionError((case["id"], "witness", witness))
        print(case["id"], "passed")
    print(len(cases), "pairs checked")


if __name__ == "__main__":
    main()
