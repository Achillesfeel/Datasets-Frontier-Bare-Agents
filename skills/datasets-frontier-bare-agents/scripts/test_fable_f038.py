import argparse
import json

import run_chain


def test_f038_notes_and_verdicts_counted_once_outside_edits(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.md").write_text("# Title\nNOTE: run dry first\nend\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1: be right", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({
        "source_root": "src", "rules_file": "RULES.md", "output": "out",
        "workflows": [{"name": "A", "files": ["a.md"]}],
        "tiers": {name: tier for name in run_chain.TIER_OF.values()}}), encoding="utf-8")
    args = argparse.Namespace(launcher=None, launcher_overhead_usd=None, bridge=None, live_index=None)
    chain = run_chain.Chain(config, args)
    chain.snapshot()
    run_chain.dump(chain.out / "w1/picks.json", {"A1": []})

    note = "NOTE @@ a.md @@ 1 @@ the owner must choose a title"
    quoted = "  NOTE: always run dry first\nVERDICT @@ sample @@ REAL @@ quoted from the file\n"
    cut = ("=== EDIT\npath: a.md\nline: 2\nrule: R1\nwhy: clearer\n"
           "--- before\nNOTE: run dry first\n--- after\n" + quoted)
    block = cut + "=== END\n"
    # name: (answer, (edits kept, notes, real, not))
    cases = {
        "verdict fields": ("VERDICT @@ A1-1-1 @@ NOT @@ REAL fault is on the next line\n"
                           "VERDICT @@ A1-1-2 @@ REAL @@ NOTE the missing flag\n", (0, [], 1, 1)),
        "whole block": (block + note, (1, [note], 0, 0)),
        "note between blocks": (block + note + "\n" + block, (2, [note], 0, 0)),
        "block with no END": (note + "\n" + cut, (0, [note], 0, 0)),
        "block with no before": ("=== EDIT\npath: a.md\n=== END\n" + note + "\n" + block, (1, [note], 0, 0)),
        "quoted END": (block + quoted + "=== END\n" + note, (1, [note], 0, 0)),
    }
    monkeypatch.setattr(chain, "oneshot", lambda stage, n: None)
    monkeypatch.setattr(chain, "failed", lambda stage, stem: False)
    wrong = {}
    for name, (answer, want) in cases.items():
        monkeypatch.setattr(chain, "answer", lambda stage, stem, text=answer: text)
        chain.w2()
        out = chain.load("w2/edits.json")["A1"]
        got = (len(out["edits"]), out["notes"], out["real"], out["not"])
        if got != want:
            wrong[name] = got
    assert wrong == {}
