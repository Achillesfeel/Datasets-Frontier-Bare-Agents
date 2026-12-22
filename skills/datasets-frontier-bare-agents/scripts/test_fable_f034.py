# F034: a pick the bridge fails on is dropped and counted with its reason; the run goes on.
import argparse
import json
import subprocess

import run_chain

BRIDGE = r'''
import sys
def call(index, route, body):
    if "refuse" in body["quote"]:
        print("holder refuses")
        sys.exit(4)
    if "crash" in body["quote"]:
        raise RuntimeError("boom")
    return {"confirmed": True}
if __name__ == "__main__":
    call(sys.argv[1], "/confirm", {"path": sys.argv[3], "line": int(sys.argv[4]), "quote": sys.argv[5]})
    print("CONFIRMED on that exact line: ok")
'''
QUOTES = ((1, "these words are fine"), (2, "the holder will refuse this"), (3, "this one makes it crash"))


def test_f034_bridge_failure_drops_pick_with_reason(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1 be clear\n", encoding="utf-8")
    (tmp_path / "bridge.py").write_text(BRIDGE, encoding="utf-8")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = {"source_root": "src", "rules_file": "RULES.md", "output": "out", "workflows": [{"name": "A", "files": ["a.md"]}],
           "tiers": {k: tier for k in ("readers", "writers", "reviewers", "deciders")}}
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    args = argparse.Namespace(launcher=None, launcher_overhead_usd=None, bridge=str(tmp_path / "bridge.py"),
                              live_index=str(tmp_path), cap_usd=5.0, over_cap_ok=False)
    chain = run_chain.Chain(str(tmp_path / "chain.json"), args)

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    # One process a pick, as when load_bridge refuses the import.
    chain._bridge = None
    with monkeypatch.context() as m:
        m.setattr(run_chain.subprocess, "run", hang)
        try:
            timed = chain.bridge_confirms("a.md", 1, "a quote that takes too long")
        except subprocess.TimeoutExpired:
            timed = "raised TimeoutExpired"
    assert timed is False, f"a timed-out bridge must drop the pick, not end the run: {timed}"
    assert [chain.bridge_confirms("a.md", n, w) for n, w in QUOTES] == [True, False, False]
    assert [f["reason"] for f in chain.bridge_failures] == [
        "the bridge timed out (120 s)", "the holder refused (exit 4)", "the bridge failed (exit 1)"]

    # In this process, through w1: the summary and the result carry the count and the reasons.
    del chain._bridge
    chain.bridge_failures.clear()
    chain.snap = chain.src
    answer = "\n".join(f"PICK @@ a.md @@ {n} @@ {w} @@ R1 @@ unclear" for n, w in QUOTES)
    monkeypatch.setattr(chain, "oneshot", lambda stage, n: None)
    monkeypatch.setattr(chain, "answer", lambda stage, stem: answer)
    chain.w1()
    assert chain._bridge is not None
    picks = json.loads((chain.out / "w1/picks.json").read_text(encoding="utf-8"))
    assert [p["line"] for p in picks["A1"]] == [1]
    failed = json.loads((chain.out / "w1/bridge_failures.json").read_text(encoding="utf-8"))
    assert [(f["line"], f["reason"]) for f in failed] == [
        (2, "the holder refused (exit 4)"), (3, "the bridge failed (RuntimeError)")]
    assert "3 handed back, 1 confirmed on their line, 2 thrown out" in chain.stat[-2]
    assert "1 the holder refused (exit 4), 1 the bridge failed (RuntimeError)" in chain.stat[-1]
