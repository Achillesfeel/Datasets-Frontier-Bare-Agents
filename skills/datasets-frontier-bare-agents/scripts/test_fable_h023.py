import importlib.util
import json
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)

USAGE = {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 4}


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def said(model, text):
    return {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]}}


def result(is_error, text):
    return {"type": "result", "is_error": is_error, "result": text, "num_turns": 1, "total_cost_usd": 0, "usage": USAGE}


def test_h023_cli_error_text_is_not_saved_as_answer(tmp_path, monkeypatch):
    packet = tmp_path / "a.md"
    packet.write_text("packet body", encoding="utf-8")
    out = tmp_path / "a.answer.md"
    limit = "You've hit your limit"
    streams = [stream(said("<synthetic>", limit), result(True, limit)),
               stream(result(True, "Prompt is too long")),
               stream(said("claude-x", "real answer"), result(False, "real answer"))]
    monkeypatch.setattr(ro.bare, "run_tree", lambda *args, **kwargs: types.SimpleNamespace(
        stdout=streams.pop(0), stderr="", returncode=1))

    out.write_text("good answer", encoding="utf-8")
    row = ro.run_one(["claude"], {}, "steps", packet, out, 5)
    assert row["ok"] is False and limit in row["error"]
    assert out.read_text(encoding="utf-8") == "good answer"   # the CLI's sentence did not replace it
    assert "answer_bytes" not in row

    out.unlink()
    row = ro.run_one(["claude"], {}, "steps", packet, out, 5)
    assert row["ok"] is False and "too long" in row["error"].lower()
    assert not out.exists()

    row = ro.run_one(["claude"], {}, "steps", packet, out, 5)   # a model's own text is still kept
    assert out.read_text(encoding="utf-8") == "real answer"
    assert row["answer_bytes"] == len("real answer")
