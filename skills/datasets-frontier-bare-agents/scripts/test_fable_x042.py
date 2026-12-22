import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_x042_result_line_with_unicode_line_separator_is_kept():
    report = "first part\u2028second part\u0085third part\u2029end"
    events = [
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {"type": "result", "subtype": "success", "is_error": False, "result": report, "num_turns": 1,
         "session_id": "s1", "total_cost_usd": 0.01},
    ]
    # As Node's JSON.stringify writes it: these characters stay raw inside the string.
    stdout = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
    assert "\u2028" in stdout
    outer, info = tw.worker_result(stdout)
    assert outer.get("subtype") == "success"
    assert not outer.get("is_error")
    assert outer.get("result") == report
