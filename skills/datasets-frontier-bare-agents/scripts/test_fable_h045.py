import argparse
import contextlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


class BrokenStderr:
    """A stderr whose reader has gone by the time the worker's progress line is printed."""

    def write(self, s):
        if "w1: done" in s:
            raise BrokenPipeError(32, "Broken pipe")
        return len(s)

    def flush(self):
        pass


def test_h045_row_written_when_stderr_broken(tmp_path, monkeypatch):
    folder = tmp_path / "w1"
    folder.mkdir()
    target = tmp_path / "live.jsonl"

    def fake_run_one(cmd, work, template, timeout):
        return {"folder": str(work), "ok": True, "turns": 1, "report": "x", "error": None, "cost_usd": 0.5}

    monkeypatch.setattr(tw, "probe", lambda cmd, work, timeout: {"cost_usd": 0.0, "input_tokens": 1})
    monkeypatch.setattr(tw, "run_one", fake_run_one)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: None)
    monkeypatch.setattr(tw.bare, "exit_on_signals", contextlib.nullcontext)
    a = argparse.Namespace(skill=[], skills="off", jobs=1, timeout=10, max_overhead_tokens=12000,
                           pulse_seconds=0, key_file=None, per_key=None, control=None)
    out = target.open("a", encoding="utf-8")
    try:
        with monkeypatch.context() as m:
            m.setattr(sys, "stderr", BrokenStderr())
            with pytest.raises(OSError):   # a closed stderr still stops the run, as before
                tw.run_wave(a, ["claude"], [folder], [], "task", out)
    finally:
        out.close()
    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1, "the finished worker's row must reach --out even when stderr is broken"
    assert json.loads(lines[0])["folder"] == str(folder)
