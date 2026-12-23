import argparse
import json
import re
from pathlib import Path

import run_chain

GUIDE = (Path(__file__).resolve().parent.parent / "references/chains.md").read_text(encoding="utf-8")


def line_with(words):
    found = [x for x in GUIDE.splitlines() if words in x]
    assert len(found) == 1, f"{len(found)} guide lines hold {words!r}"
    return found[0]


def job(tmp_path, monkeypatch, body, edit):
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    src, target = tmp_path / "plugins", tmp_path / "worktree"
    for folder in (src, target):
        folder.mkdir()
        (folder / "a.md").write_bytes(body)
    (tmp_path / "RULES.md").write_bytes(b"R1 be clear\n")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = tmp_path / "chain.json"
    cfg.write_text(json.dumps({"source_root": "plugins", "rules_file": "RULES.md", "output": "chain-out",
                               "workflows": [{"name": "A", "files": ["a.md"]}],
                               "tiers": {t: tier for t in run_chain.TIER_OF.values()}}), encoding="utf-8")
    # Real progress for the real `checked`: every stage is fingerprinted by the chain itself.
    chain = run_chain.Chain(str(cfg), argparse.Namespace(launcher=None, launcher_overhead_usd=None))
    chain.snapshot(fresh=True)
    out = chain.out
    for s in run_chain.STAGES:
        (out / s / "packets").mkdir(parents=True)
    run_chain.dump(out / "w1/picks.json", {})
    run_chain.dump(out / "w2/edits.json", {})
    edits = [{"id": "F1", "path": "a.md", "line": "1", "rule": "R1", "why": "w", **edit}]
    run_chain.dump(out / "final/A-edits.json", {"edits": edits, "dropped": []})
    run_chain.put(out / "final/A-FINAL.md", "kept 1\n")
    run_chain.put(out / "final/attempt.txt", "1")
    done = {s: chain.fingerprint(s) for s in [*run_chain.STAGES, "final"]}
    run_chain.dump(out / "progress.json", {"attempt": "1", "inputs": chain.inputs(chain.snap), "completed": done})
    return out, target / "a.md", ["apply", str(cfg), "--target", str(target)]


def test_c059_repeat_after_a_hand_edit_puts_a_skipped_edit_in_a_second_place(tmp_path, monkeypatch):
    out, f, argv = job(tmp_path, monkeypatch, b"step one\nmid\nstep one\n",
                       {"before": "step one", "after": "step 1"})
    assert run_chain.main(argv) == 1
    assert "NOT APPLIED  F1  a.md" in (out / "final/APPLY.md").read_text(encoding="utf-8")
    f.write_bytes(b"step 1\nmid\nstep one\n")          # the user puts the skipped edit in by hand
    assert run_chain.main(argv) == 0
    assert f.read_bytes() == b"step 1\nmid\nstep 1\n"  # one decision, now in two places


def test_c059_repeat_without_the_record_applies_an_edit_twice(tmp_path, monkeypatch):
    out, f, argv = job(tmp_path, monkeypatch, b"intro\nend\n", {"before": "end", "after": "end\nmore"})
    assert run_chain.main(argv) == 0
    assert run_chain.main(argv) == 0                   # with the record: left alone
    assert f.read_bytes() == b"intro\nend\nmore\n"
    assert "already in   F1  a.md" in (out / "final/APPLY.md").read_text(encoding="utf-8")
    (out / "final/applied.json").unlink()
    assert run_chain.main(argv) == 0
    assert f.read_bytes() == b"intro\nend\nmore\nmore\n"


def test_c059_guide_sends_both_cases_and_a_new_run_to_a_fresh_copy():
    line = line_with("A repeated `apply` on the same target")
    assert "`final/applied.json`" in line and "`already in`" in line
    rule = line[line.index("fresh copy"):]
    for case in ("is lost", "edited by hand", "new `run`"):
        assert case in rule, case


def test_c056_c058_guide_names_what_the_code_prints_and_a_heading_that_exists():
    row = line_with("| 1 | `apply` skipped")
    assert "`NOT APPLIED`" in row and "`final/APPLY.md`" in row
    code = Path(run_chain.__file__).read_text(encoding="utf-8")
    assert 'f"NOT APPLIED  ' in code and 'f"already in   ' in code
    heads = {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", GUIDE, re.M)}
    links = re.findall(r"\]\(#([^)]+)\)", GUIDE)
    assert "control-cost" in links and set(links) <= heads
