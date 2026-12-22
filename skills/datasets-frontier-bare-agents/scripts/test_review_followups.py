"""Follow-ups from the independent review of the launcher fixes (B1-3, B1-6)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_run_tool_worker import _base, _main, tw  # noqa: E402  (the launcher module exactly as that file loads it)

bare = tw.bare


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def test_a_retry_notice_the_run_recovered_from_is_not_a_limit():
    recovered = stream({"type": "system", "subtype": "api_retry", "error_status": 429, "error": "rate_limit"},
                       {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
                       {"type": "result", "subtype": "error_max_turns", "is_error": True, "result": "Reached the turn cap of 14"})
    assert bare.limit_hit("", recovered) is False


def test_an_error_result_that_names_the_limit_still_stops_even_when_pretty_printed():
    assert bare.limit_hit("", stream({"type": "result", "is_error": True, "result": "Claude AI usage limit reached|1766400000"})) is True
    assert bare.limit_hit("", json.dumps({"is_error": True, "result": "You've hit your session limit"}, indent=2)) is True


@pytest.mark.parametrize("report, answer, recovered", [
    ('{"verdict": "works"}', {"verdict": "works"}, False),
    ('I used the skill.\n```json\n{"verdict": "works"}\n```\nDone.', {"verdict": "works"}, True),
    ("VERDICT: WORKS", None, None),
])
def test_json_answer_flag_adds_the_parsed_object_and_says_when_prose_was_dropped(monkeypatch, capsys, tmp_path, report, answer, recovered):
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    reply = {"is_error": False, "result": report, "num_turns": 3, "total_cost_usd": 0.5}
    monkeypatch.setattr(tw, "run_tree", lambda *a, **k: type("P", (), {"stdout": json.dumps(reply), "stderr": "", "returncode": 0})())
    out = tmp_path / "o.jsonl"
    code, _ = _main(monkeypatch, capsys, *_base(tmp_path), "--out", str(out), "--json-answer")
    row = json.loads(out.read_text())
    assert code == 0 and row["ok"] and row["report"] == report      # pass or fail is never changed by the flag
    if answer is None:
        assert "answer" not in row
    else:
        assert row["answer"] == answer and row["answer_recovered"] is recovered
        assert ("characters outside" in row.get("answer_note", "")) is recovered


def test_without_the_flag_no_parsed_object_is_added(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    reply = {"is_error": False, "result": '{"verdict": "works"}', "num_turns": 3, "total_cost_usd": 0.5}
    monkeypatch.setattr(tw, "run_tree", lambda *a, **k: type("P", (), {"stdout": json.dumps(reply), "stderr": "", "returncode": 0})())
    out = tmp_path / "o.jsonl"
    code, _ = _main(monkeypatch, capsys, *_base(tmp_path), "--out", str(out))
    row = json.loads(out.read_text())
    assert code == 0 and "answer" not in row and row["answer_form"] == "whole"


def test_every_worker_is_told_it_is_a_bare_worker(monkeypatch):
    # A guard hook can read this to tell a worker from the user's own chat. Measured need: a "read my memory file
    # first" hook refused every worker's first tool call, and one worker of six never started.
    monkeypatch.setenv("PATH", "x")
    assert bare.worker_env()["BARE_AGENTS_WORKER"] == "1"
    monkeypatch.setenv("BARE_AGENTS_WORKER", "0")
    assert bare.worker_env()["BARE_AGENTS_WORKER"] == "1"
