import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_f057_rows_carry_run_id(tmp_path, monkeypatch):
    steps = tmp_path / "steps.md"
    steps.write_text("Do the task.\n", encoding="utf-8")
    packets = tmp_path / "packets"
    packets.mkdir()
    for name in ("a.md", "b.md"):
        (packets / name).write_text("packet body\n", encoding="utf-8")
    state = {"ok": False}

    def fake_run_one(cmd, env, steps, packet, out, timeout, contract=False, accept_embedded=False):
        row = {"packet": str(packet), "answer": str(out), "ok": state["ok"], "cost_usd": 0.0, "cost_known": True,
               "seconds": 1.0, "input_tokens": 5, "output_tokens": 2}
        if not state["ok"]:
            row["error"] = "boom"
        return row

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0.0
        return 0

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude-fake")
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    argv = ["--prompt-file", str(steps), "--packets-dir", str(packets), "--model", "haiku", "--jobs", "2",
            "--budget-usd", "0.5"]

    assert ro.main(argv) == 10
    state["ok"] = True
    assert ro.main(argv) == 0

    lines = (packets / "answers" / "results.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert len(rows) == 4                                   # earlier rows are kept, not deleted or rewritten
    assert [r["ok"] for r in rows] == [False, False, True, True]
    ids = [r.get("run_id") for r in rows]
    assert all(isinstance(i, str) and i for i in ids), "every row must carry its run's id"
    assert ids[0] == ids[1] and ids[2] == ids[3]            # one id per run
    assert ids[0] != ids[2]                                 # stale ok:false rows can be told from the rerun
