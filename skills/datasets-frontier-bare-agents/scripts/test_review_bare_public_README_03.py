"""Guards for benchmarks/README.md: its job keys, links and recounted figures."""

import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parents[2]
BENCH = ROOT / "benchmarks"
README = BENCH / "README.md"
LINK = re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
KEY = re.compile(r"`([a-z]+(?:_[a-z]+)+)`")


def read(path):
    return path.read_text(encoding="utf-8")


def sections(text):
    """Map each heading's GitHub anchor to the text under it, up to the next heading."""
    out, slug = {}, ""
    for line in text.splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip().lower()
            slug = re.sub(r"[^a-z0-9 -]", "", title).replace(" ", "-")
            out[slug] = ""
        elif slug:
            out[slug] += line + "\n"
    return out


def local_links(text):
    for target in LINK.findall(text):
        if not target.startswith(("http://", "https://")):
            path, _, anchor = target.partition("#")
            yield (BENCH / path).resolve(), anchor


def test_each_job_key_is_real_and_linked_to_its_documentation():
    # A key the page names must be one workflow.py reads, and the section that
    # names it must link the guide section that documents it.
    source = read(SCRIPTS / "workflow.py")
    found = set()
    for body in sections(read(README)).values():
        documented = ""
        for path, anchor in local_links(body):
            if path.suffix == ".md" and anchor and path.is_file():
                documented += sections(read(path)).get(anchor, "")
        for key in KEY.findall(body):
            found.add(key)
            assert f'"{key}"' in source, f"{key} is not a job key in workflow.py"
            assert f"`{key}`" in documented, f"{key} is named with no link to its documentation"
    assert "check_model" in found  # the scan must not pass by finding nothing


def test_local_links_and_anchors_resolve():
    links = list(local_links(read(README)))
    assert links
    for path, anchor in links:
        assert path.exists(), path
        if anchor:
            assert anchor in sections(read(path)), f"{path.name}#{anchor}"


def test_result_sentences_match_a_score_py_recount():
    done = subprocess.run(
        [sys.executable, "-I", "-B", "score.py"],
        cwd=BENCH, capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    rows = {}
    for line in done.stdout.splitlines():
        name, _, counts = line.partition(" ")
        rows[name] = json.loads(counts)
    review, challenge = rows["review"], rows["challenge"]
    each = review["each_label"]
    assert review["rejected_bad"] == challenge["rejected_bad"]
    assert review["accepted_good"] == challenge["accepted_good"] == each
    assert challenge["exact_counterexamples"] == challenge["rejected_bad"]
    text = read(README)
    rejected = review["rejected_bad"]
    assert f"each rejected {rejected} of {each} faulty proposals" in text
    assert f"Neither rejected any of the {each} correct proposals" in text
    assert f"an exact counterexample in all {rejected} of its rejections" in text


def test_ladder_definition_gives_the_baseline_stop():
    # The measured runs set stop_if_baseline_passes, and the bullets under the
    # table count runs that "rightly changed nothing".
    para = next(p for p in read(README).split("\n\n") if p.startswith("One-shot means"))
    assert "`stop_if_baseline_passes`" in para
    assert "untouched files" in para
