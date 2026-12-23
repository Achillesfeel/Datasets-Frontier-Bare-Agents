import os
import signal
import sys
import threading
import time
from types import SimpleNamespace

import bare

PID = 4242


def gone(alive, limit=10.0, pause=0.05):
    """Poll, bounded, until alive() is false. A fixed sleep lets a leftover that is slow to start pass as stopped."""
    end = time.monotonic() + limit
    while alive():
        if time.monotonic() >= end:
            return False
        time.sleep(pause)
    return True


def alive(pid):
    """POSIX only: os.kill(pid, 0) asks there, and ends the process on Windows."""
    try:
        os.waitpid(pid, os.WNOHANG)   # an orphan handed to this process (pytest as PID 1) stays a zombie until collected
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_x005_reused_group_is_not_killed(tmp_path, monkeypatch):
    """A collected worker's pid may belong to a stranger: its group is spared, real leftovers are still stopped."""
    if os.name == "posix":   # real processes: a leftover of a collected worker is still stopped
        note = tmp_path / "leftover.pid"
        # The worker names its leftover before it ends, so the pid is known however slowly the leftover starts.
        worker = ("import pathlib, subprocess, sys; n = subprocess.DEVNULL; "
                  "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], stdin=n, stdout=n, stderr=n); "
                  f"pathlib.Path({str(note)!r}).write_text(str(p.pid), encoding='ascii')")
        done = bare.run_tree([sys.executable, "-c", worker], cwd=tmp_path, env=bare.worker_env(), timeout=60)
        assert done.returncode == 0
        pid = int(note.read_text(encoding="ascii"))
        stopped = gone(lambda: alive(pid))
        if not stopped:
            os.kill(pid, signal.SIGKILL)   # do not leave it behind for two minutes
        assert stopped, "the worker's leftover was not stopped"

    # Simulated process table: only bare's own view of os and signal is replaced, not the global modules.
    pids, groups, killed = set(), set(), []

    def kill(pid, sig):
        assert sig == 0, "only an existence check is expected"
        if pid not in pids:
            raise ProcessLookupError(pid)

    def killpg(pgid, sig):
        if pgid not in groups:
            raise ProcessLookupError(pgid)
        killed.append(pgid)

    monkeypatch.setattr(bare, "os", SimpleNamespace(name="posix", kill=kill, killpg=killpg))
    monkeypatch.setattr(bare, "signal", SimpleNamespace(SIGKILL=9))

    def stopped(action, returncode, live_pids, live_groups):
        pids.clear()
        groups.clear()
        killed.clear()
        pids.update(live_pids)
        groups.update(live_groups)
        tree = bare.WorkerTree.__new__(bare.WorkerTree)
        tree.lock = threading.Lock()
        tree.job = None
        tree.proc = SimpleNamespace(pid=PID, returncode=returncode, kill=lambda: None)
        getattr(tree, action)()
        return list(killed)

    for action in ("close", "kill"):
        # collected, and a stranger now leads a group with the same number
        assert stopped(action, 0, {PID}, {PID}) == [], f"{action}() killed an unrelated process group"
        # collected, but something the worker started is still in its group
        assert stopped(action, 0, set(), {PID}) == [PID]
        # collected, and nothing is left
        assert stopped(action, 0, set(), set()) == []
        # not collected: the pid is still the worker's own
        assert stopped(action, None, {PID}, {PID}) == [PID]
