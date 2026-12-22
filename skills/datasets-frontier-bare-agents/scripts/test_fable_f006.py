"""A repeated stop signal must not leave worker trees running. Real signals, fake trees, no claude call."""
import contextlib
import signal
import threading
from types import SimpleNamespace

import pytest

import bare


def test_f006_repeat_signal_does_not_abandon_trees(monkeypatch):
    # Windows has no SIGHUP; SIGBREAK stands in for it, so the POSIX path runs there too.
    hup = getattr(signal, "SIGHUP", None) or signal.SIGBREAK
    monkeypatch.setattr(signal, "SIGHUP", hup, raising=False)
    monkeypatch.setattr(bare, "os", SimpleNamespace(name="posix"))
    term, intr = signal.SIGTERM, signal.SIGINT
    before = [signal.getsignal(s) for s in (term, hup, intr)]

    def run(first, repeat, nested, cleanup_inside):
        killed, sent = set(), []

        class Tree:
            def kill(self):
                killed.add(self)
                if not sent:   # the repeat arrives while the first tree is being stopped
                    sent.append(signal.getsignal(repeat))
                    if sent[0] is not signal.SIG_DFL:   # the default would end pytest itself
                        signal.raise_signal(repeat)

        trees = {Tree(), Tree(), Tree()}
        monkeypatch.setattr(bare, "LIVE_TREES", trees)
        monkeypatch.setattr(bare, "STOPPING", threading.Event())
        with pytest.raises((SystemExit, KeyboardInterrupt)):
            try:
                with bare.exit_on_signals():
                    try:
                        with bare.exit_on_signals() if nested else contextlib.nullcontext():
                            signal.raise_signal(first)
                    finally:
                        if cleanup_inside:
                            bare.kill_all_trees()
            finally:
                if not cleanup_inside:
                    bare.kill_all_trees()
        assert killed == trees
        assert sent[0] is not signal.SIG_DFL
        assert bare.STOPPING.is_set()
        assert [signal.getsignal(s) for s in (term, hup, intr)] == before

    for cleanup_inside in (True, False):
        for nested in (False, True):
            for first, repeat in ((term, term), (term, hup), (intr, term), (intr, hup), (intr, intr), (term, intr)):
                run(first, repeat, nested, cleanup_inside)
