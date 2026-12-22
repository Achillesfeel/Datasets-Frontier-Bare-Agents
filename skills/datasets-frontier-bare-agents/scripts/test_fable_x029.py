"""Offline test for finding X029: the answer must be written on a Python whose Path.write_text has no newline=.
No agent is started; run with: python -m pytest -q test_x029.py
"""
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_x029_answer_written_without_write_text_newline(tmp_path, monkeypatch):
    def write_text_39(self, data, encoding=None, errors=None):   # Path.write_text as it is before Python 3.10
        with self.open(mode="w", encoding=encoding, errors=errors) as f:
            return f.write(data)

    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "line one\nline two\n"}]}},
              {"type": "result", "is_error": False, "result": "line one\nline two\n", "num_turns": 1,
               "total_cost_usd": 0.5, "usage": {"input_tokens": 10, "output_tokens": 4}}]
    stdout = "\n".join(json.dumps(e) for e in events)
    packet = tmp_path / "p.md"
    packet.write_bytes(b"the packet")
    out = tmp_path / "p.answer.md"
    monkeypatch.setattr(Path, "write_text", write_text_39)
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: SimpleNamespace(stdout=stdout, stderr="", returncode=0))
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)

    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 5)

    assert row["ok"] is True, row
    assert row["answer_bytes"] == 18
    assert out.read_bytes() == b"line one\nline two\n"
