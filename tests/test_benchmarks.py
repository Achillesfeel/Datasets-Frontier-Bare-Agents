"""Tests for benchmarks/: its recount and the figures on its page. Offline."""
import json
import re
import runpy
import shutil
import subprocess
import sys
from itertools import product
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"
SCORE = SCRIPTS.parents[2] / "benchmarks" / "score.py"


def _rows(cases):
    return [
        {"case": case, "stage": stage, "model": model, "label": label, "rep": rep,
         "valid": True, "correct": True, "alive": label == "good",
         "exact_proof": False, "trace": False}
        for case, stage, model, label, rep in product(
            cases, ("review", "challenge"), ("H", "S", "O"), ("good", "bad"), range(1, 4))
    ]


def _score(tmp_path, capsys, cases, rows):
    # score.py reads its inputs from its own folder, so run a copy beside made-up inputs.
    script = tmp_path / "score.py"
    shutil.copyfile(SCORE, script)
    (tmp_path / "pairs.json").write_text(json.dumps([{"id": c} for c in cases]), encoding="utf-8")
    (tmp_path / "review-counts.json").write_text(json.dumps(rows), encoding="utf-8")
    runpy.run_path(str(script))["main"]()
    out = {}
    for line in capsys.readouterr().out.splitlines():
        stage, _, report = line.partition(" ")
        if stage in ("review", "challenge"):
            out[stage] = json.loads(report)
    return out


def test_ninth_complete_pair_is_scored_not_called_incomplete(tmp_path, capsys):
    cases = [f"case{i}" for i in range(9)]
    rows = _rows(cases)
    out = _score(tmp_path, capsys, cases, rows)
    # 9 cases x 3 models x 3 repeats for each label.
    assert out["review"]["each_label"] == 81
    assert out["challenge"]["accepted_good"] == 81


def test_missing_row_is_still_refused(tmp_path, capsys):
    cases = [f"case{i}" for i in range(9)]
    try:
        _score(tmp_path, capsys, cases, _rows(cases)[:-1])
    except ValueError as error:
        assert "Incomplete or repeated" in str(error)
    else:
        raise AssertionError("a missing assignment was scored")


def test_invalid_row_that_reads_alive_is_not_counted_as_an_accept(tmp_path, capsys):
    cases = [f"case{i}" for i in range(8)]
    rows = _rows(cases)
    for label in ("good", "bad"):
        row = next(r for r in rows if r["stage"] == "review" and r["label"] == label)
        row.update(valid=False, correct=False, alive=True)
    out = _score(tmp_path, capsys, cases, rows)
    review = out["review"]
    assert review["invalid"] == 2
    assert review["accepted_good"] == 71
    assert review["accepted_bad"] == 0
    assert (review["accepted_good"] + review["accepted_bad"] + review["rejected_bad"]
            + review["invalid"]) == 2 * review["each_label"]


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
    assert f"each rejected the faulty proposal in {rejected} of {each} assessments" in text
    assert f"Both roles accepted the eight correct proposals in all {each} assessments per role" in text
    assert f"an exact counterexample in all {rejected} of its rejections" in text


def test_ladder_definition_gives_the_baseline_stop():
    # The measured runs set stop_if_baseline_passes, and the bullets under the
    # table count runs that "rightly changed nothing".
    para = next(p for p in read(README).split("\n\n") if p.startswith("One-shot means"))
    assert "`stop_if_baseline_passes`" in para
    assert "untouched files" in para
