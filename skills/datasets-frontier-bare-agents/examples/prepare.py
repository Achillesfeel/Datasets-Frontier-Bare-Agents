"""Make a new editable example job. No model calls, checks or launches."""
import argparse
import json
from pathlib import Path
import shutil
import sys


HERE = Path(__file__).resolve().parent
INSTALLED_PAIRS = {"2.8.13": "1.15.4", "2.8.12": "1.15.3", "2.8.11": "1.15.2", "2.8.10": "1.15.1", "2.8.9": "1.15.0", "2.8.7": "1.13.2"}


def neighbouring_prefetch():
    """Resolve a sibling checkout or the exact matching installed pair."""
    script = Path("skills/datasets-frontier-prefetch/scripts/job_packet.py")
    if len(HERE.parents) < 4:
        return HERE / script  # Too shallow for a sibling; main() asks for --prefetch.
    parent = HERE.parents[3]
    paired_version = INSTALLED_PAIRS.get(HERE.parents[2].name)
    if parent.name == "datasets-frontier-bare-agents" and paired_version:
        match = parent.parent / "datasets-frontier-prefetch" / paired_version / script
        if match.is_file():
            return match
    names = ("Datasets-Frontier-Prefetch", "datasets-frontier-prefetch", "prefetch")
    if parent.name == "plugins" and HERE.parents[2].name == "bare-agents":
        names = ("prefetch", "Datasets-Frontier-Prefetch", "datasets-frontier-prefetch")
    for name in names:
        path = parent / name / script
        if path.is_file():
            return path
    return parent / "Datasets-Frontier-Prefetch" / script


PREFETCH = neighbouring_prefetch()
CHALLENGE = (
    'Choose your own difficult case beyond the usual small archives and page sizes. '
    'Set input to a JSON object like {"total":9,"size":4,"page":3}. '
    'Use integers only, from 0 to 1000000 for total and 1 to 1000000 for size and page. '
    'Set expected and observed to objects with two integer fields, e.g. '
    '{"page_count":3,"first_row":8}. Compute both functions even for an empty '
    'archive or a page past the end. first_row is the zero-based offset. '
    'Use challenge if the results differ, clear if equal. Cite the decisive proposed line.'
)
EXAMPLES = {
    "notice": {
        "files": ["brief.md", "notice.txt"],
        "editable": ["notice.txt"],
        "recipe": "contest",
        "jobs": 2,
        "writers": [
            {"instruction": "Appeal to someone with a book they have finished."},
            {"instruction": "Appeal to someone looking for their next favourite read."},
        ],
    },
    "paging": {
        "files": ["pages.py", "rows.py"],
        "recipe": "review",
        "jobs": 1,
    },
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("example", choices=EXAMPLES)
    parser.add_argument("destination", type=Path, help="A directory that does not yet exist")
    parser.add_argument("--prefetch", type=Path, default=PREFETCH, help="Path to job_packet.py")
    parser.add_argument("--adversarial", action="store_true", help="Challenge paging repairs with a local witness")
    parser.add_argument("--contest", action="store_true", help="Compare two paging repairs")
    args = parser.parse_args()
    if args.example != "paging" and (args.adversarial or args.contest):
        parser.error("These switches apply to paging. The notice already runs a contest.")
    if not args.prefetch.is_file():
        parser.error("Give --prefetch the path to Prefetch's scripts/job_packet.py.")
    template = HERE / args.example
    dest = args.destination.resolve()
    try:
        dest.mkdir(parents=True)
    except FileExistsError:
        parser.error("Choose a new directory. Existing jobs are kept intact.")
    try:
        src = dest / "src"
        src.mkdir()
        job = dict(EXAMPLES[args.example], root=str(src), output=str(dest / "result"),
                   request=(template / "request.txt").read_text(encoding="utf-8").strip(),
                   prefetch=str(args.prefetch.resolve()), model="haiku", budget_usd=0.30,
                   check=[sys.executable, "-I", "-B", str(dest / "check.py")])
        for name in job["files"]:
            shutil.copyfile(template / "src" / name, src / name)
        shutil.copyfile(template / "check.py", dest / "check.py")
        if args.contest:
            job.update(recipe="contest", jobs=2)
        if args.adversarial:
            if args.contest:
                job["adversarial"] = True
            else:
                job["recipe"] = "adversarial"
            job["stages"] = {"challenge": {"instruction": CHALLENGE}}
            job["witness_check"] = [sys.executable, "-I", "-B", str(dest / "witness.py")]
            shutil.copyfile(template / "witness.py", dest / "witness.py")
        path = dest / "JOB.json"
        path.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
    except BaseException:
        # A half-made folder would make the rerun refuse a job that does not exist.
        shutil.rmtree(dest, ignore_errors=True)
        raise
    # The job is written; a code page that lacks the name must not fail the run.
    encoding = sys.stdout.encoding or "utf-8"
    print(str(path).encode(encoding, "backslashreplace").decode(encoding))


if __name__ == "__main__":
    main()
