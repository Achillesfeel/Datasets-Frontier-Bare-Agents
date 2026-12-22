import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_h022_non_utf8_packet_warns_in_row(tmp_path, monkeypatch):
    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
              {"type": "result", "is_error": False, "result": "done", "num_turns": 1, "total_cost_usd": 0.5,
               "usage": {"input_tokens": 10, "output_tokens": 4}}]
    sent = []

    def fake_run_tree(cmd, input=None, **kwargs):
        sent.append(input)
        return SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)

    monkeypatch.setattr(ro.bare, "run_tree", fake_run_tree)
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)

    bad = tmp_path / "ansi.md"
    bad.write_bytes(b"price list: caf\xe9 \x805\n")   # Windows-1252, not UTF-8
    row = ro.run_one(["claude"], {}, "Summarise.", bad, tmp_path / "ansi.answer.md", 5)
    assert row["ok"] is True and "\ufffd" in sent[0]   # still sent, as before
    assert len(row.get("warnings", [])) == 1, "a packet that is not UTF-8 was sent damaged with no warning in its row"
    assert "not valid UTF-8" in row["warnings"][0] and ": 2 byte sequence" in row["warnings"][0]

    good = tmp_path / "utf8.md"
    good.write_bytes("a real \ufffd, caf\u00e9 \u20ac5\n".encode("utf-8"))
    row = ro.run_one(["claude"], {}, "Summarise.", good, tmp_path / "utf8.answer.md", 5)
    assert row["ok"] is True and "warnings" not in row
