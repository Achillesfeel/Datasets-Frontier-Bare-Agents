import argparse
import contextlib
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h044_probe_runs_under_signal_guard(tmp_path, monkeypatch):
    guard = {"depth": 0}
    seen = []
    killed = []

    @contextlib.contextmanager
    def fake_exit_on_signals():
        guard["depth"] += 1
        try:
            yield
        finally:
            guard["depth"] -= 1

    def fake_probe(cmd, folder, timeout):
        seen.append(guard["depth"] > 0)
        raise SystemExit(143)   # what a hang-up or a plain kill becomes under exit_on_signals

    monkeypatch.setattr(tw.bare, "exit_on_signals", fake_exit_on_signals)
    monkeypatch.setattr(tw, "probe", fake_probe)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: killed.append(1))
    a = argparse.Namespace(skill=[], timeout=10)

    with pytest.raises(SystemExit):
        tw.run_wave(a, ["claude"], [tmp_path], [], "task", None)

    assert seen == [True], "the probe ran outside bare.exit_on_signals(), so a hang-up would orphan it"
    assert killed == [1], "the probe's tree was not stopped on the way out"
