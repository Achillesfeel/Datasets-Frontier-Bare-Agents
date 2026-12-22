import json

import workflow


class FakeJob:
    recipe = "quick"
    ladder = []
    unconfirmed = 0
    timeout = 60

    def __init__(self, path, launcher, drafting=None):
        self.output = path.parent / "out"

    def plan(self):
        return {"ceiling_usd": 0.1}


def test_h064_report_write_failure_keeps_exit_code(tmp_path, monkeypatch, capsys):
    def execute(self):
        self.patches["w1"] = "--- a/x.py\n+++ b/x.py\n"
        return "w1"

    def full_disk(path, text):
        raise OSError(28, "No space left on device", str(path))

    monkeypatch.setattr(workflow, "Job", FakeJob)
    monkeypatch.setattr(workflow.Run, "execute", execute)
    monkeypatch.setattr(workflow, "put", full_disk)

    code = workflow.main(["run", str(tmp_path / "job.json"), "--execute", "--cap-usd", "1"])

    captured = capsys.readouterr()
    # A finished run must not be reported as an invalid job (exit 2).
    assert code == 0, f"exit {code}, stderr: {captured.err}"
    shown = json.loads(captured.out.strip().splitlines()[-1])
    assert shown["verdict"] == "fix"
    assert shown["selected"] == "w1"
    assert "reported_usd" in shown
    assert "No space left" in captured.err
