"""Replay one challenge. Exit 0 for a mismatch, 1 for a match, 2 for invalid evidence."""
import json
from pathlib import Path
import runpy
import sys


def integers(value, fields):
    if (type(value) is not dict or set(value) != fields
            or any(type(n) is not int for n in value.values())):
        raise ValueError(f"Expected integer fields {sorted(fields)}.")
    return value


def replay(reply):
    case = integers(reply["input"], {"total", "size", "page"})
    total, size, page = case["total"], case["size"], case["page"]
    if not (0 <= total <= 1_000_000 and 1 <= size <= 1_000_000 and 1 <= page <= 1_000_000):
        raise ValueError("Paging input outside the supported range.")
    for key in ("expected", "observed"):
        integers(reply[key], {"page_count", "first_row"})
    status = "clear" if reply["expected"] == reply["observed"] else "challenge"
    if reply["status"] != status:
        raise ValueError("Challenge status and prediction disagree.")

    # Import the trusted checker next to this script, never the proposed modules.
    checker = runpy.run_path(str(Path(__file__).resolve().with_name("check.py")))
    calculate, expression = checker["calculate"], checker["expression"]
    actual = {
        "page_count": calculate(expression("pages.py"), total=total, size=size),
        "first_row": calculate(expression("rows.py"), page=page, size=size),
    }
    reference = {"page_count": len(range(0, total, size)), "first_row": (page - 1) * size}
    print(json.dumps({"input": case, "reference": reference, "actual": actual}))
    if actual != reference:
        return 0
    print("WITNESS: MATCH")
    return 1


if __name__ == "__main__":
    # A crash exits 1 as well, so the workflow also needs the last line WITNESS: MATCH before it accepts a match.
    try:
        code = replay(json.load(sys.stdin.buffer))
    except (Exception, SystemExit) as exc:
        print(f"Cannot verify case ({type(exc).__name__}).", file=sys.stderr)
        code = 2
    sys.exit(code)
