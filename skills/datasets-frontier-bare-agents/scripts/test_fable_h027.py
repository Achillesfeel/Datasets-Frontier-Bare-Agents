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


class Pipe:
    broken = False

    def write(self, text):
        if self.broken:
            raise BrokenPipeError(32, "Broken pipe")
        return len(text)

    def flush(self):
        if self.broken:
            raise BrokenPipeError(32, "Broken pipe")


def test_h027_closed_stderr_does_not_cancel_packets(tmp_path, monkeypatch):
    packets = []
    for i in range(3):
        p = tmp_path / f"p{i}.md"
        p.write_text("packet body\n", encoding="utf-8")
        packets.append(p)
    pipe = Pipe()

    def fake_run_one(cmd, env, steps, packet, out, timeout, contract=False, accept_embedded=False):
        pipe.broken = True   # the reader of stderr goes away while the batch is running
        return {"packet": str(packet), "answer": str(out), "ok": True, "seconds": 1.0, "input_tokens": 10,
                "output_tokens": 5, "cost_usd": 0.1, "cost_known": True}

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0.0
        return 0

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro.bare, "worker_env", lambda names: {})
    monkeypatch.setattr(ro.bare, "exit_on_signals", contextlib.nullcontext)
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    monkeypatch.setattr(sys, "stderr", pipe)
    out_dir = tmp_path / "out"
    a = argparse.Namespace(out_dir=str(out_dir), pass_env=[], max_output_tokens=100, model="haiku", budget_usd=0.5,
                           effort=None, contract=False, timeout=5, accept_embedded_json=False)

    code = ro.launch(a, packets, "steps", 1, 2.0)

    rows = [json.loads(line) for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert code == 0
    assert len(rows) == 3 and all(r["ok"] for r in rows)
