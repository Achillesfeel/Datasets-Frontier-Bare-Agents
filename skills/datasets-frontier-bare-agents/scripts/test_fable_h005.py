"""H005: a stop signal that arrives inside WorkerTree.close must still leave the tree for kill_all_trees."""
import threading

import pytest

import bare


class _InterruptedLock:
    """Stands for a SIGTERM that arrives as close() reaches its kill step."""

    def __enter__(self):
        raise bare._SignalExit(143)

    def __exit__(self, *exc):
        return False


def test_h005_close_interrupted_keeps_tree(monkeypatch):
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    monkeypatch.setattr(bare, "STOPPING", threading.Event())
    tree = bare.WorkerTree.__new__(bare.WorkerTree)   # no real process is started
    tree.job = None
    tree.lock = _InterruptedLock()
    tree._killpg = lambda: None
    killed = []
    tree.kill = lambda: killed.append(tree)
    bare.LIVE_TREES.add(tree)

    with pytest.raises(bare._SignalExit):
        tree.close()
    bare.kill_all_trees()   # what exit_on_signals does after the signal
    assert killed == [tree], "the interrupted close dropped the tree before its leftovers were killed"

    tree.lock = threading.Lock()   # an undisturbed close still lets go of the tree
    tree.close()
    assert tree not in bare.LIVE_TREES
