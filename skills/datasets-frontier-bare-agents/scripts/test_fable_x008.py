"""X008: SIGQUIT (Ctrl+\\) must stop the workers like SIGTERM and SIGHUP do. POSIX is simulated, so this runs on Windows."""
import types

import pytest

import bare


def test_x008_sigquit_stops_workers(monkeypatch):
    handlers = {}
    fake = types.SimpleNamespace(SIGTERM=15, SIGHUP=1, SIGQUIT=3, SIGKILL=9, SIG_IGN=object(), SIG_DFL=object())
    fake.getsignal = lambda sig: handlers.get(sig, fake.SIG_DFL)

    def set_handler(sig, handler):
        previous = handlers.get(sig, fake.SIG_DFL)
        handlers[sig] = handler
        return previous

    fake.signal = set_handler
    stopped = []
    monkeypatch.setattr(bare, "signal", fake)
    monkeypatch.setattr(bare, "os", types.SimpleNamespace(name="posix"))   # only bare sees POSIX, not pytest
    monkeypatch.setattr(bare, "kill_all_trees", lambda: stopped.append(True))

    with pytest.raises(SystemExit) as caught:
        with bare.exit_on_signals():
            handler = fake.getsignal(fake.SIGQUIT)
            assert handler is not fake.SIG_DFL, "SIGQUIT keeps its default action: the launcher dies and workers run on"
            handler(fake.SIGQUIT, None)   # the user presses Ctrl+\

    assert caught.value.code == 128 + fake.SIGQUIT
    assert stopped == [True]   # the worker trees were stopped on the way out
    assert fake.getsignal(fake.SIGQUIT) is fake.SIG_DFL   # the old handler is back after the block
