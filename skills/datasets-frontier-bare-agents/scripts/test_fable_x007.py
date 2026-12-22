import _thread
import threading
import types

import pytest

import bare


class _Child:
    """Stands for a worker that fork has already started."""
    pid = 0
    returncode = 0
    stdin = types.SimpleNamespace(reconfigure=lambda **kw: None)

    def __init__(self):
        self.killed = False

    def poll(self):
        return 0

    def kill(self):
        self.killed = True

    def communicate(self, input=None):
        return "", ""


def test_x007_signal_during_popen_still_stops_worker(monkeypatch):
    started = []

    def fake_popen(*args, **kwargs):
        child = _Child()
        started.append(child)                     # the fork has happened: the worker runs
        if threading.current_thread() is threading.main_thread():
            raise KeyboardInterrupt               # the signal lands in the main thread, inside Popen
        _thread.interrupt_main()                  # a signal raises only in the main thread
        return child

    monkeypatch.setattr(bare.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(bare, "_windows_job", lambda pid: None)
    monkeypatch.setattr(bare.WorkerTree, "_killpg", lambda self: None)
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    monkeypatch.setattr(bare, "STOPPING", threading.Event())

    with pytest.raises(KeyboardInterrupt):
        bare.probe(["claude"], env={}, timeout=5)

    assert len(started) == 1
    assert started[0].killed, "a worker started just as the stop arrived was left running"
