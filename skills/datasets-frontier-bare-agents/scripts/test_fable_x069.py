import signal

import workflow


def test_x069_sigterm_sighup_reach_accounting(tmp_path, monkeypatch):
    # Simulate POSIX signal delivery: a fake handler table, and SIGHUP defined even on Windows.
    table, finished, state = {}, [], {}
    monkeypatch.setattr(signal, "SIGHUP", getattr(signal, "SIGHUP", 1), raising=False)
    monkeypatch.setattr(signal, "getsignal", lambda s: table.get(s, signal.SIG_DFL))
    monkeypatch.setattr(signal, "signal", lambda s, h: table.__setitem__(s, h))

    class FakeJob:
        timeout = 60

        def __init__(self, *args):
            self.output = state["out"]

        def plan(self):
            return {"ceiling_usd": 0.5}

    class FakeRun:
        def __init__(self, job, cap, prior):
            pass

        def execute(self):
            # The signal arrives during a paid batch. With the default action the process
            # would die here, and the accounting path would never run.
            handler = signal.getsignal(state["sent"])
            if callable(handler):
                handler(state["sent"], None)
            return "w1"

        def finish(self, code, reason, chosen=None, verdict=None):
            finished.append(code)
            return code

    monkeypatch.setattr(workflow, "Job", FakeJob)
    monkeypatch.setattr(workflow, "Run", FakeRun)

    def run(tag, sent):
        state.update(out=tmp_path / tag, sent=sent)
        argv = ["run", str(tmp_path / "job.json"), "--execute", "--cap-usd", "1"]
        return workflow.main(argv)

    for tag, sent in (("term", signal.SIGTERM), ("hup", signal.SIGHUP)):
        table.clear()
        assert run(tag, sent) == 130, f"{tag}: signal left at its default action, so the run dies unaccounted"
    assert finished == [130, 130]

    # A hangup that is already ignored, as under nohup, must stay ignored.
    table.clear()
    table[signal.SIGHUP] = signal.SIG_IGN
    assert run("nohup", signal.SIGHUP) == 0
    assert table[signal.SIGHUP] is signal.SIG_IGN
