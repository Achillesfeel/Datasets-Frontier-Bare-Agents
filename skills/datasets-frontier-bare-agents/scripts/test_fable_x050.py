import argparse
import contextlib
importlib = __import__("importlib.util")
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_x050_probe_runs_under_exit_on_signals(tmp_path, monkeypatch):
    state = {"inside": False, "seen": [], "killed": 0}

    @contextlib.contextmanager
    def guard():
        # Stands in for the POSIX SIGTERM/SIGHUP handlers: records whether they are installed.
        state["inside"] = True
        try:
            yield
        finally:
            state["inside"] = False

    def fake_probe(cmd, folder, timeout):
        state["seen"].append(state["inside"])
        raise SystemExit(143)   # what the handler raises when a plain kill arrives during the probe

    def fake_kill():
        state["killed"] += 1

    monkeypatch.setattr(tw.bare, "exit_on_signals", guard)
    monkeypatch.setattr(tw, "probe", fake_probe)
    monkeypatch.setattr(tw, "kill_all_trees", fake_kill)
    a = argparse.Namespace(skill=[], timeout=10, jobs=1)
    with pytest.raises(SystemExit):
        tw.run_wave(a, ["claude"], [tmp_path], [], "task", None)
    assert state["seen"] == [True], "the probe ran without the signal handlers installed"
    assert state["killed"] == 1, "the probe's process tree was not stopped on the way out"
