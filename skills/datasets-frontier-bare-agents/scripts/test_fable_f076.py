import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_f076_result_write_failure_does_not_stop_the_wave(tmp_path, monkeypatch):
    folders = [tmp_path / name for name in ("emoji", "removed", "healthy")]
    for folder in folders:
        folder.mkdir()
    reports = {"emoji": "cut \ud83d", "removed": "paid report", "healthy": "all good"}
    started = []

    def fake_run_tree(cmd, **kwargs):
        folder = kwargs["cwd"]
        started.append(folder.name)
        if folder.name == "removed":
            folder.rmdir()
        event = {"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
                 "num_turns": 1, "result": reports[folder.name]}
        return SimpleNamespace(stdout=json.dumps(event), stderr="", returncode=0)

    monkeypatch.setattr(tw, "probe", lambda *args, **kwargs: {"input_tokens": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw, "run_tree", fake_run_tree)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: None)
    out = tmp_path / "live.jsonl"
    a = SimpleNamespace(skill=[], timeout=5, max_overhead_tokens=100, out=out, pulse_seconds=0,
                        key_file=None, per_key=None, jobs=1, control=None)

    try:
        code = tw.run_all(a, ["claude"], folders, [], "task")
    except (OSError, UnicodeError) as exc:
        code = exc

    assert code == 10, f"one folder's write failure ended the wave: {code!r}"
    assert started == ["emoji", "removed", "healthy"]
    rows = {Path(r["folder"]).name: r for r in map(json.loads, out.read_text(encoding="utf-8").splitlines())}
    assert rows["emoji"]["ok"] and rows["healthy"]["ok"]
    assert json.loads((folders[0] / "result.json").read_text(encoding="utf-8"))["result"] == "cut ?"
    assert not rows["removed"]["ok"] and rows["removed"]["report"] == "paid report"
    assert "could not write its result files" in rows["removed"]["error"]
