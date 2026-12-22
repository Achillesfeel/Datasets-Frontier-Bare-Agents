import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h032_deeply_nested_control_file_warns_and_keeps_values(tmp_path, monkeypatch):
    control = tmp_path / "control.json"
    control.write_text("[" * 100000, encoding="utf-8")
    warnings = []
    monkeypatch.setattr(tw, "warn_once", warnings.append)
    live = {"jobs": 3, "per_key": None, "stagger": 0, "pause": False}
    before = dict(live)
    try:
        tw.read_control(control, live, False)
    except RecursionError as exc:
        raise AssertionError(f"read_control let RecursionError escape: {exc}")
    assert live == before
    assert len(warnings) == 1
    assert "not readable as JSON" in warnings[0] and "keeping the last good values" in warnings[0]
