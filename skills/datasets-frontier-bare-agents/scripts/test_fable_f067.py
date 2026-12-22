import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def _stream(text):
    events = [
        {"type": "assistant", "message": {"model": "m", "stop_reason": "tool_use",
                                          "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                                  "content": text}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "done", "num_turns": 2,
         "stop_reason": "end_turn", "session_id": "s1"},
    ]
    return chr(10).join(json.dumps(e) for e in events)


def test_f067_os_permission_denied_is_not_a_refusal():
    ran_and_failed = ("cat: /etc/shadow: Permission denied",
                      "git@host: Permission denied (publickey).",
                      "error: request denied by the user table; role not allowed to use it")
    for text in ran_and_failed:
        outer, info = tw.worker_result(_stream(text))
        assert "refused" not in info and "refusal_error" not in info, text
        assert not outer.get("permission_denials"), text
        assert info["tool_calls"] == 1 and not info["last_tool_refused"]
    real_refusals = ("Claude requested permissions to use Bash, but you haven't granted it yet.",
                     "Permission to use Bash has been denied.",
                     "PreToolUse:Bash hook error: blocked by the guard")
    for text in real_refusals:
        outer, info = tw.worker_result(_stream(text))
        assert info["refused"] == 1 and "every tool call was refused" in info["refusal_error"], text
        assert outer["permission_denials"] == [{"tool_use_id": "t1", "tool_name": "Bash"}]
