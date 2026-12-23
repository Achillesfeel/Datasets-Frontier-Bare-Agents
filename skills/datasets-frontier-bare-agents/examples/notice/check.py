"""Check the candidate against the original brief, from the candidate directory."""
from pathlib import Path


def check():
    brief = Path(__file__).resolve().parent / "src" / "brief.md"
    details = brief.read_text(encoding="utf-8-sig").split("\n---\n")[-1].splitlines()
    # utf-8-sig, as workflow.py reads originals: a Notepad byte-order mark is not part of the opening.
    lines = Path("notice.txt").read_text(encoding="utf-8-sig").splitlines()
    if len(details) != 3 or not lines or lines[1:] != details:
        raise SystemExit("After the opening, copy the three approved lines exactly.")
    hook = lines[0]
    if not (hook == hook.strip() and hook.endswith("?") and hook.count("?") == 1
            and any(c.isalpha() for c in hook) and len(hook) <= 65):
        raise SystemExit("Start with one question, up to 65 characters including the question mark.")
    if any(not (c.isalpha() or c in " ,'-?!\u2019\u2013\u2014") for c in hook):
        raise SystemExit("Use words and simple punctuation only, without links or numbers.")
    print("One short question and all three approved lines match the brief's format.")


if __name__ == "__main__":
    check()
