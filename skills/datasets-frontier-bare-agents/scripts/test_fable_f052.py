import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_oneshot as ro  # noqa: E402


@pytest.mark.parametrize("model, said, is_error, answer, subtype, expected", [
    ("claude-haiku", "", False, "", "success", "empty answer"),
    ("claude-haiku", "", False, " \n", "success", "empty answer"),
    ("<synthetic>", "", False, "", "success", "empty answer"),
    ("<synthetic>", "the agent broke", False, "", "success", "the agent broke"),
    ("claude-haiku", "", True, "the agent broke", "success", "the agent broke"),
    ("claude-haiku", "", True, "", "error_during_execution", "error_during_execution"),
])
def test_f052_blank_answer_is_reported_as_empty(tmp_path, monkeypatch, model, said, is_error, answer, subtype, expected):
    events = [
        {"type": "assistant", "message": {"model": model, "content": [
            {"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": said}]}},
        {"type": "result", "is_error": is_error, "result": answer, "subtype": subtype, "num_turns": 1,
         "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 5}},
    ]
    stdout = "\n".join(json.dumps(event) for event in events)
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda *args, **kwargs: SimpleNamespace(stdout=stdout, stderr="", returncode=0))
    packet = tmp_path / "pack.md"
    packet.write_text("some packet", encoding="utf-8")

    row = ro.run_one(["claude"], {}, "Do the task.", packet, tmp_path / "pack.answer.md", 5)

    assert row["ok"] is False
    assert row["error"] == expected
    assert row["limit_hit"] is False
