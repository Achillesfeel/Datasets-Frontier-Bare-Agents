"""Offline test for F024: a check that times out has its whole tree stopped and counts as a failed check.

The check is a launcher that starts a worker, waits for its first write and then sleeps past the timeout.
The worker appends to a file ten times a second, so a worker that survives is seen as a file that keeps growing.
No model call. Run with: python3 -m pytest -q test_f024_check_timeout.py
"""
import sys
import time
import types

import flow_io

CHECK = """
import os, subprocess, sys, time
subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])
while not os.path.exists(sys.argv[2]):
    time.sleep(0.02)
time.sleep(20)
"""

# The worker ends by itself after 20 s, so the unfixed code does not leave it behind for good.
WORKER = """
import sys, time
for _ in range(200):
    with open(sys.argv[1], "a") as f:
        f.write("x")
    time.sleep(0.1)
"""


def test_f024_timeout_stops_tree(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    check, worker, beat = tmp_path / "check.py", tmp_path / "worker.py", tmp_path / "beat"
    check.write_text(CHECK, "utf-8")
    worker.write_text(WORKER, "utf-8")
    # A short timeout keeps the test cheap. Only a PC too busy to start the worker inside it pays for a longer one.
    for timeout in (1, 4, 15):
        job = types.SimpleNamespace(
            root=tmp_path,
            output=tmp_path / "out",
            check=[sys.executable, str(check), str(worker), str(beat)],
            witness=None,
            timeout=timeout,
            share_check_output=False,
        )
        # The unfixed code raises subprocess.TimeoutExpired here and returns no check_exit.
        feedback = flow_io.build(job, f"a{timeout}", {"x.txt": b"x\n"})
        assert feedback == {"check_exit": "timeout"}
        if beat.exists():
            break
    assert beat.exists(), "the worker never started, so the test proved nothing"
    time.sleep(0.3)   # a write that was under way when the tree was stopped
    size = beat.stat().st_size
    time.sleep(0.7)   # seven more writes from a worker that survived
    assert beat.stat().st_size == size, "the worker outlived the timed-out check"
