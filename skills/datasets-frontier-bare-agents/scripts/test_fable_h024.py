import importlib.util
import json
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_h024_incomplete_answer_reports_failed_write(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    out = tmp_path / "p.answer.md"
    out.mkdir()   # writing the answer to a directory fails with an OSError on every platform
    events = [
        {"type": "assistant", "message": {"stop_reason": "max_tokens",
                                          "content": [{"type": "text", "text": "a partial answer"}]}},
        {"type": "result", "is_error": False, "result": "a partial answer", "num_turns": 1,
         "total_cost_usd": 0.5, "stop_reason": "max_tokens",
         "usage": {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                   "output_tokens": 40}},
    ]
    stdout = "\n".join(json.dumps(e) for e in events)
    proc = types.SimpleNamespace(stdout=stdout, stderr="", returncode=0)
    monkeypatch.setattr(ro.bare, "run_tree", lambda *args, **kwargs: proc)
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)

    row = ro.run_one(["claude"], {}, "Do the task.", packet, out, 30)

    assert row["ok"] is False
    assert "answer_bytes" not in row
    assert "incomplete answer (max_tokens, exit 0)" in row["error"]
    assert "cannot write the answer" in row["error"]
