import argparse
import contextlib
import importlib.util
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_h026_usage_limit_keeps_earlier_answers_of_packets_not_started(tmp_path, monkeypatch):
    packets = []
    answers = tmp_path / "answers"
    answers.mkdir()
    for name in ("a", "b", "c"):
        p = tmp_path / f"{name}.md"
        p.write_text("packet body\n", encoding="utf-8")
        packets.append(p)
        (answers / f"{name}.answer.md").write_text("old paid answer", encoding="utf-8")
    (answers / "b.recovered.json").write_text("{}", encoding="utf-8")
    sent = []

    def fake_run_one(cmd, env, steps, packet, out, timeout, contract=False, accept_embedded=False):
        sent.append(packet.name)
        return {"packet": str(packet), "answer": str(out), "ok": False, "error": "usage limit reached",
                "limit_hit": True, "cost_usd": 0, "cost_known": True}

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0
        return 0

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro.bare, "worker_env", lambda names: {})
    monkeypatch.setattr(ro.bare, "exit_on_signals", contextlib.nullcontext)
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    a = argparse.Namespace(out_dir=None, pass_env=[], max_output_tokens=32000, model="haiku", budget_usd=0.5,
                           effort=None, contract=False, accept_embedded_json=False, timeout=900)

    code = ro.launch(a, packets, "steps", 1, 1.6)

    assert code == 11
    assert sent == ["a.md"]
    assert not (answers / "a.answer.md").exists()   # the packet that was started is still cleared
    assert (answers / "b.answer.md").read_text(encoding="utf-8") == "old paid answer"
    assert (answers / "b.recovered.json").exists()
    assert (answers / "c.answer.md").read_text(encoding="utf-8") == "old paid answer"
    rows = [json.loads(line) for line in (answers / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert [r["ok"] for r in rows] == [False, False, False]
    assert rows[1]["error"] == "not started: usage limit"
