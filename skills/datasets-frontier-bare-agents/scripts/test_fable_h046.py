import contextlib
import importlib.util
import types
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h046_probe_runs_inside_exit_on_signals(tmp_path, monkeypatch):
    active, seen, killed = [], [], []

    @contextlib.contextmanager
    def fake_exit_on_signals():
        active.append(1)
        try:
            yield
        finally:
            active.pop()

    def fake_probe(cmd, folder, timeout):
        seen.append(bool(active))
        return {"error": "stopped for the test"}

    monkeypatch.setattr(tw.bare, "exit_on_signals", fake_exit_on_signals)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: killed.append(1))
    monkeypatch.setattr(tw, "probe", fake_probe)
    a = types.SimpleNamespace(skill=[], timeout=5, max_overhead_tokens=12000)

    assert tw.run_wave(a, ["claude"], [tmp_path], [], "task", None) == 12
    # The fault: the probe ran with SIGHUP and SIGTERM still at their default action.
    assert seen == [True]
    assert killed == []

    def exiting_probe(cmd, folder, timeout):
        raise SystemExit(1)   # what a caught signal becomes

    monkeypatch.setattr(tw, "probe", exiting_probe)
    with pytest.raises(SystemExit):
        tw.run_wave(a, ["claude"], [tmp_path], [], "task", None)
    assert killed == [1]
    assert active == []
