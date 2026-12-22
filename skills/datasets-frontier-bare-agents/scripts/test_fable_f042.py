import argparse
import json

import run_chain


def test_f042_unreadable_or_locked_file_is_not_applied(tmp_path, monkeypatch):
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    names = ["a.md", "b.md", "c.md", "d.md"]
    src, target = tmp_path / "plugins", tmp_path / "worktree"
    for folder in (src, target):
        folder.mkdir()
        for n in names:
            (folder / n).write_bytes(b"intro\nstep one\nend\n")
    (target / "b.md").write_bytes(b"caf\xe9\nstep one\nend\n")   # cp1252, not UTF-8
    (tmp_path / "RULES.md").write_bytes(b"R1 be clear\n")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = tmp_path / "chain.json"
    cfg.write_text(json.dumps({"source_root": "plugins", "rules_file": "RULES.md", "output": "chain-out",
                               "workflows": [{"name": "A", "files": names}],
                               "tiers": {t: tier for t in run_chain.TIER_OF.values()}}), encoding="utf-8")
    # Real progress for the real `checked`: every stage is fingerprinted by the chain itself.
    chain = run_chain.Chain(str(cfg), argparse.Namespace(launcher=None, launcher_overhead_usd=None))
    chain.snapshot(fresh=True)
    out = chain.out
    for s in run_chain.STAGES:
        (out / s / "packets").mkdir(parents=True)
    run_chain.dump(out / "w1/picks.json", {})
    run_chain.dump(out / "w2/edits.json", {})
    edits = [{"id": f"F{i}", "path": n, "line": "2", "rule": "R1", "why": "w", "before": "step one",
              "after": "step 1"} for i, n in enumerate(names, 1)]
    run_chain.dump(out / "final/A-edits.json", {"edits": edits, "dropped": []})
    run_chain.put(out / "final/A-FINAL.md", "kept 4\n")
    run_chain.put(out / "final/attempt.txt", "1")
    done = {s: chain.fingerprint(s) for s in [*run_chain.STAGES, "final"]}
    run_chain.dump(out / "progress.json", {"attempt": "1", "inputs": chain.inputs(chain.snap), "completed": done})
    real = run_chain.swap

    def locked(p, data):
        if p.name == "c.md":
            raise PermissionError("c.md is locked")
        real(p, data)

    monkeypatch.setattr(run_chain, "swap", locked)
    argv = ["apply", str(cfg), "--target", str(target)]
    assert run_chain.main(argv) == 1          # the old code exits 2 here, on b.md
    report = (out / "final/APPLY.md").read_text(encoding="utf-8")
    assert "applied      F1  a.md" in report and "applied      F4  d.md" in report
    assert "NOT APPLIED  F2  b.md" in report and "NOT APPLIED  F3  c.md" in report
    assert (target / "d.md").read_bytes() == b"intro\nstep 1\nend\n"
    assert (target / "c.md").read_bytes() == b"intro\nstep one\nend\n"
    # The lock is gone: c.md goes in now, a.md and d.md are left alone, b.md is still left out.
    monkeypatch.setattr(run_chain, "swap", real)
    assert run_chain.main(argv) == 1
    assert (target / "c.md").read_bytes() == b"intro\nstep 1\nend\n"
    assert (target / "a.md").read_bytes() == b"intro\nstep 1\nend\n"
    newest = (out / "final/APPLY.md").read_text(encoding="utf-8").split("# Applied to")[1]
    assert "applied      F3  c.md" in newest and "NOT APPLIED  F2  b.md" in newest
    assert newest.count("already in") == 2
