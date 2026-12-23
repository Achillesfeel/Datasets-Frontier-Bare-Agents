import subprocess
import types
from decimal import Decimal

import pytest

import workflow


def test_h062_timed_out_check_is_not_interrupted(tmp_path, monkeypatch):
    def hang(job, name, files, **kwargs):
        if name == "r2":
            raise KeyboardInterrupt   # Ctrl+C while the check runs
        raise subprocess.TimeoutExpired(["check"], job.timeout)

    monkeypatch.setattr(workflow, "build", hang)
    monkeypatch.setattr(workflow, "apply_lines", lambda originals, editable, reply: dict(originals))
    monkeypatch.setattr(workflow, "patch", lambda originals, files: "")
    job = types.SimpleNamespace(
        output=tmp_path, timeout=7, editable=["a.py"], ladder=[], recipe="gated", unconfirmed=0, waves={}
    )
    run = workflow.Run(job, Decimal("1"))
    run.originals = {"a.py": b"x = 1\n"}
    reply = {"status": "fix", "edits": [], "reason": "try"}

    assert run.attempt("r1", reply) is False
    assert run.candidates["r1"]["failure"] == "check timed out after 7s"
    # A build cut off by Ctrl+C leaves an event with neither an exit nor a timeout.
    with pytest.raises(KeyboardInterrupt):
        run.attempt("r2", reply)

    assert run.finish(6, "ladder exhausted: no rung passed the check") == 6
    summary = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")
    assert "| Build | r1 | Timed out |" in summary
    assert "| Build | r2 | Interrupted |" in summary
    stages = workflow.load(tmp_path / "result.json")["stages"]
    assert stages[0] == {"stage": "build", "name": "r1", "timeout": 7}
    assert stages[1] == {"stage": "build", "name": "r2"}
