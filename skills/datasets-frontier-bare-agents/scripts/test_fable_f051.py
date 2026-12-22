import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_oneshot as ro  # noqa: E402

OBJ = {"status": "complete", "answer": "a", "evidence": [], "proposed_edits": [], "missing_context": [], "uncertainties": []}


@pytest.mark.parametrize("case", ["timeout", "empty", "too_big", "limit", "clean", "answer_blocked", "recovered_blocked"])
def test_f051_no_stale_files_and_failed_write_keeps_cost(case, tmp_path, monkeypatch):
    steps, first, packet, out_dir = (tmp_path / n for n in ("steps.txt", "a.md", "x.md", "out"))
    for path in (steps, first, packet):
        path.write_text("some text", encoding="utf-8")
    out_dir.mkdir()
    out, saved = out_dir / "x.answer.md", out_dir / "x.recovered.json"
    out.write_text("old answer", encoding="utf-8")
    saved.write_text("{}", encoding="utf-8")
    blocked = {"answer_blocked": out, "recovered_blocked": saved}.get(case)

    def load_check(cmd, env, a, folder, say):
        a.probe_cost = 0
        if case == "empty":  # emptied after the command line was checked
            packet.write_text("", encoding="utf-8")
        return 0

    def run_tree(cmd, **kwargs):
        if case == "timeout":
            raise subprocess.TimeoutExpired(cmd, 5)
        if blocked:
            blocked.unlink(missing_ok=True)
            blocked.mkdir()  # writing a file here now raises OSError on every system
        text = {"limit": "usage limit", "recovered_blocked": f"Here it is: {json.dumps(OBJ)} Done."}.get(case, "new answer")
        result = {"type": "result", "is_error": case == "limit", "result": text, "num_turns": 1, "total_cost_usd": 0.5,
                  "usage": {"input_tokens": 10, "output_tokens": 40}}
        return SimpleNamespace(stdout=json.dumps(result), stderr="", returncode=0)

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "load_check", load_check)
    monkeypatch.setattr(ro, "LIMIT_PATTERN", re.compile("usage limit"))
    monkeypatch.setattr(ro.bare, "run_tree", run_tree)
    if case == "too_big":
        monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 1)
    args = ["--prompt-file", str(steps), "--model", "haiku", "--budget-usd", "1", "--jobs", "1", "--out-dir", str(out_dir)]
    for path in ([first, packet] if case == "limit" else [packet]):
        args += ["--packet", str(path)]
    ro.main(args + (["--contract"] if case == "recovered_blocked" else []))
    row = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["packet"] == str(packet) and row["ok"] is (case == "clean")
    if blocked:
        assert row["cost_usd"] == 0.5 and row["output_tokens"] == 40
        assert str(blocked) in row["error"]
    else:
        kept = case == "limit"   # a packet not started keeps its earlier paid answer (H026); its row says ok false
        assert saved.exists() is kept, "stale recovered file"
        want = {"clean": "new answer", "limit": "old answer"}.get(case)
        assert (out.read_text(encoding="utf-8") if out.exists() else None) == want
