import argparse
import json

import pytest

import run_chain

NAMES = ["a.md", "b.md"]
EDIT = {"id": "F1", "path": "a.md", "line": "2", "rule": "R1", "why": "w", "before": "step one", "after": "step 1"}


def make(tmp_path, monkeypatch, done=True):
    """A chain over two small files; with `done`, real progress for the real `checked`, one decided edit in final/."""
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    src, target = tmp_path / "plugins", tmp_path / "worktree"
    for folder in (src, target):
        folder.mkdir()
        for n in NAMES:
            (folder / n).write_bytes(b"intro\nstep one\nend\n")
    (tmp_path / "RULES.md").write_bytes(b"R1 be clear\n")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = tmp_path / "chain.json"
    cfg.write_text(json.dumps({"source_root": "plugins", "rules_file": "RULES.md", "output": "chain-out",
                               "workflows": [{"name": "A", "files": NAMES}],
                               "tiers": {t: tier for t in run_chain.TIER_OF.values()}}), encoding="utf-8")
    chain = run_chain.Chain(str(cfg), argparse.Namespace(launcher=None, launcher_overhead_usd=None, bridge=None))
    chain.snapshot(fresh=True)
    out = chain.out
    if done:
        for s in run_chain.STAGES:
            (out / s / "packets").mkdir(parents=True)
        run_chain.dump(out / "w1/picks.json", {})
        run_chain.dump(out / "w2/edits.json", {})
        run_chain.dump(out / "final/A-edits.json", {"edits": [EDIT], "dropped": []})
        run_chain.put(out / "final/A-FINAL.md", "kept 1\n")
        run_chain.put(out / "final/attempt.txt", "1")
        fp = {s: chain.fingerprint(s) for s in [*run_chain.STAGES, "final"]}
        run_chain.dump(out / "progress.json", {"attempt": "1", "inputs": chain.inputs(chain.snap), "completed": fp})
    return chain, cfg, target


def at_w4(chain, monkeypatch, dropped=()):
    """Ready to call w4() alone: the writers' edits are on disk and no decider is started."""
    run_chain.dump(chain.out / "w2/edits.json",
                   {s: {"edits": [], "dropped": list(dropped), "notes": []} for s in chain.slices})
    chain.progress = {"attempt": "1", "completed": {}}
    monkeypatch.setattr(chain, "checked", lambda stages: {"attempt": "1"})
    monkeypatch.setattr(chain, "oneshot", lambda stage, n: None)


def test_c166_empty_header_field_does_not_swallow_the_next_line(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    block = "=== EDIT\nid:\npath: a.md\nline: 2\nrule:\nwhy: because\n--- before\nstep one\n--- after\nstep 1\n=== END\n"
    good, dropped = chain.parse_edits(block, NAMES, "T")
    assert dropped == []          # the old code drops it: `id:` took "path: a.md", so no path was left
    assert [(e["id"], e["path"], e["rule"], e["why"]) for e in good] == [("T-01", "a.md", "", "because")]


def test_c168_rerun_of_w1_moves_old_bridge_failures_aside(tmp_path, monkeypatch):
    # Characterization: begin() already archives w1/ before w1 runs again, so no old list stays beside new picks.
    chain, _, _ = make(tmp_path, monkeypatch)
    run_chain.dump(chain.out / "w1/bridge_failures.json", [{"reason": "old"}])
    chain.begin("w1")
    assert not (chain.out / "w1/bridge_failures.json").exists()
    assert len(list((chain.out / "previous").glob("*/w1/bridge_failures.json"))) == 1


def test_c170_marker_line_quoted_in_an_edit_does_not_lose_the_report(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    at_w4(chain, monkeypatch, dropped=[{**EDIT, "dropped": "x"}])
    reply = ("=== EDIT\nid: F1\npath: a.md\nline: 2\nrule: R1\nwhy: w\n--- before\nstep one\n--- after\n"
             "step 1\n=== FINAL\n=== END\n=== FINAL\nkept 1, changed 0\n")
    monkeypatch.setattr(chain, "answer", lambda stage, stem: reply)
    chain.w4()                    # the old code stops here with code 4: three parts, not two
    assert (chain.out / "final/A-FINAL.md").read_text(encoding="utf-8") == "kept 1, changed 0\n"
    edits = chain.load("final/A-edits.json")["edits"]
    assert [e["after"] for e in edits] == ["step 1\n=== FINAL"]


@pytest.mark.parametrize("reply", ["no marker at all\n", "edits\n=== FINAL\n   \n"])
def test_c170_reply_without_a_report_still_stops(tmp_path, monkeypatch, reply):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    at_w4(chain, monkeypatch, dropped=[{**EDIT, "dropped": "x"}])
    monkeypatch.setattr(chain, "answer", lambda stage, stem: reply)
    with pytest.raises(run_chain.Stop) as stop:
        chain.w4()
    assert stop.value.code == 4 and "final report" in stop.value.why


def test_c171_final_that_cannot_be_moved_into_place_is_a_stop(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    at_w4(chain, monkeypatch)
    # A real refusal on Windows: the move cannot replace a folder that holds a file.
    run_chain.put(chain.out / "final/held.txt", "held")
    with pytest.raises(run_chain.Stop) as stop:     # the old code lets the OSError out
        chain.w4()
    assert stop.value.code == 4 and "final" in stop.value.why
    assert (chain.out / "w4/decisions/A-FINAL.md").is_file()


@pytest.mark.parametrize("error", [OSError("disk full"), KeyError("id"), KeyboardInterrupt()])
def test_c172_spend_is_reported_when_a_stage_dies_without_a_stop(tmp_path, monkeypatch, error):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)

    def w1():
        chain.spend.append(dict(agents=2, answered=1, probes=0, reported_usd=0.25, unknown=1))
        raise error

    monkeypatch.setattr(chain, "w1", w1)
    with pytest.raises(type(error)) as raised:
        chain.run_stages("w1", ["w1"])
    assert raised.value is error                    # the same error still reaches the caller
    text = (chain.out / "STOPPED.md").read_text(encoding="utf-8")   # the old code writes no STOPPED.md
    assert "0.250000 dollars reported" in text and type(error).__name__ in text
    assert not (chain.out / "final/SUMMARY.md").exists()


def test_c172_a_report_that_cannot_be_written_does_not_hide_the_error(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    error = OSError("disk full")

    def w1():
        raise error

    def full(*a, **k):
        raise OSError("still full")

    monkeypatch.setattr(chain, "w1", w1)
    monkeypatch.setattr(chain, "summary", full)
    with pytest.raises(OSError) as raised:
        chain.run_stages("w1", ["w1"])
    assert raised.value is error


def test_c173_apply_waits_its_turn_on_the_output_folder(tmp_path, monkeypatch, capsys):
    chain, cfg, target = make(tmp_path, monkeypatch)
    argv = ["apply", str(cfg), "--target", str(target)]
    with run_chain.only_run(chain.out):             # another run or apply holds the folder
        assert run_chain.main(argv) == 2            # the old code applies beside it and returns 0
        assert "another run is using the output folder" in capsys.readouterr().err
        assert (target / "a.md").read_bytes() == b"intro\nstep one\nend\n"
        assert not (chain.out / "final/applied.json").exists()
    assert run_chain.main(argv) == 0
    assert (target / "a.md").read_bytes() == b"intro\nstep 1\nend\n"


def test_c178_unreadable_old_report_does_not_hide_what_was_applied(tmp_path, monkeypatch, capsys):
    chain, cfg, target = make(tmp_path, monkeypatch)
    (chain.out / "final/APPLY.md").write_bytes(b"# Applied to caf\xe9\n")   # cp1252, not UTF-8
    assert run_chain.main(["apply", str(cfg), "--target", str(target)]) == 0   # the old code exits 2 here
    io = capsys.readouterr()
    assert "1 applied, 0 not" in io.out
    assert "APPLY.md" in io.err and "invalid or incomplete run data" not in io.err
    assert (target / "a.md").read_bytes() == b"intro\nstep 1\nend\n"
    assert (chain.out / "final/APPLY.md").read_bytes() == b"# Applied to caf\xe9\n"
