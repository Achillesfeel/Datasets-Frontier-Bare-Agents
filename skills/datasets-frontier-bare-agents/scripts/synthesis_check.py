#!/usr/bin/env python3
"""Cross-check the structured evidence in two JSON lists. The claim's words are not read. Never open cited paths."""

import argparse
import ntpath
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from flow_io import load, require


def missing(value):
    return value is None or (isinstance(value, str) and value.strip() in ("", "None"))


def short(value, limit=80):
    """Show untrusted text on one bounded line of printable ASCII."""
    text = str(value)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return "".join(c if " " <= c <= "~" else ascii(c)[1:-1] for c in text)


def read(path):
    """Name the input file when its contents cannot be decoded or parsed."""
    try:
        return load(path)
    except ValueError as exc:
        raise ValueError(f"{path.name}: {short(exc, 200)}") from exc


def row_id(value, label):
    require(type(value) in (str, int) and not missing(value), f"{label} needs a row ID")
    return str(value)


def evidence(row, label, findings):
    """Return the comparable place, the place to show, and the literal evidence.

    Keep missing values distinct from disagreement. Compare any remaining evidence.
    """
    absent = [key for key in ("path", "line", "says") if missing(row.get(key))]
    if absent:
        findings.append(f"MISSING VALUE in {label} ({', '.join(absent)})")
    path, line, says = (row.get(key) for key in ("path", "line", "says"))
    shown = None
    if not missing(path):
        require(isinstance(path, str) and "\0" not in path, f"{label} needs a path string")
        shown = short(path.replace("\\", "/"), 260)
        path = ntpath.normcase(ntpath.normpath(path))
    if not missing(line):
        if isinstance(line, str) and line.isascii() and line.isdecimal():
            line = int(line)
        require(type(line) is int and line > 0, f"{label} needs a positive line number")
    if not missing(says):
        require(isinstance(says, str), f"{label} needs text in says")
    place = where = None
    if "path" not in absent and "line" not in absent:
        place, where = (path, line), f"{shown}:{short(line)}"
    return place, where, None if "says" in absent else says


def spelling(row):
    """The path as the row spells it, with only separators and dot segments made alike. A path with a drive or a share is
    a Windows one, where case never tells two files apart."""
    path = ntpath.normpath(row["path"]) if isinstance(row.get("path"), str) else ""
    return ntpath.normcase(path) if ntpath.splitdrive(path)[0] else path


def check(finders, synthesis):
    require(isinstance(finders, list), "finders must be a JSON list")
    require(isinstance(synthesis, list), "synthesis must be a JSON list")
    require(bool(synthesis), "synthesis is empty, nothing to check")
    findings = []
    by_id, first_at = {}, {}
    for n, row in enumerate(finders, 1):
        label = f"finder {n}"
        require(isinstance(row, dict), f"{label} must be an object")
        key = row_id(row.get("id"), label)
        require(key not in by_id, f"duplicate finder ID {short(key)} at {label}")
        place, where, says = evidence(row, label, findings)
        by_id[key] = (place, where, says, spelling(row))
        if place is not None and says is not None:
            first, spot, opinion, spelled = first_at.setdefault(place, (label, where, says, spelling(row)))
            if opinion != says and spelled != spelling(row):
                findings.append(f"CASE DIFFERS {spot} in {first} and {where} in {label}: one file, or two?")
            elif opinion != says:
                findings.append(f"FINDERS DISAGREE {spot} between {first} and {label}")

    for n, row in enumerate(synthesis, 1):
        label = f"synthesis {n}"
        require(isinstance(row, dict), f"{label} must be an object")
        require(
            isinstance(row.get("claim"), str) and row["claim"].strip(), f"{label} needs claim text"
        )
        place, where, says = evidence(row, label, findings)
        if missing(row.get("row")):
            findings.append(f"NO ROW in {label}: {short(' '.join(row['claim'].split()))}")
            continue
        key = row_id(row["row"], label)
        if key not in by_id:
            findings.append(f"UNKNOWN ROW {short(key)} in {label}")
            continue
        source, source_where, opinion, spelled = by_id[key]
        if place is not None and source is not None and place != source:
            findings.append(
                f"WRONG PLACE {short(key)} in {label}: cites {where}, finder has {source_where}"
            )
        elif place is not None and source is not None and spelling(row) != spelled:
            findings.append(f"CASE DIFFERS {short(key)} in {label}: cites {where}, finder has {source_where}. One file, or two?")
        if says is not None and opinion is not None and says != opinion:
            spot = source_where or where
            advice = f"re-read {spot}" if spot else "no complete place to re-read"
            findings.append(f"CONTRADICTS {short(key)} in {label}: {advice}")
    return findings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("finders", type=Path, metavar="FINDERS.json")
    parser.add_argument("synthesis", type=Path, metavar="SYNTHESIS.json")
    args = parser.parse_args(argv)
    try:
        finders, synthesis = read(args.finders), read(args.synthesis)
        findings = check(finders, synthesis)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(short(exc, 600))
    for finding in findings:
        print(finding)
    if not findings:
        print(f"Claims {len(synthesis)}: every one cites a row and repeats its value.")
        print("The words of each claim were not compared.")
    print(f"Findings {len(findings)}. Read each claim against its source to check its meaning.")
    return int(bool(findings))


if __name__ == "__main__":
    sys.exit(main())
