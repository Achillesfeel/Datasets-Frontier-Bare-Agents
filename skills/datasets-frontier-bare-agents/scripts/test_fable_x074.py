import signal
import types
from decimal import Decimal

import pytest

import workflow


def test_x074_signal_kill_is_named_in_reports(tmp_path, monkeypatch):
    # Simulates POSIX, where a killed child has a negative return code. Windows also defines SIGSEGV.
    status = -int(signal.SIGSEGV)
    killed = f"{status} (killed by SIGSEGV)"
    monkeypatch.setattr(workflow, "build", lambda *args, **kwargs: {"check_exit": status})
    job = types.SimpleNamespace(
        output=tmp_path, recipe="gated", unconfirmed=0, timeout=60, check=["check"], witness=["witness"],
        editable=["a.py"], ladder=[(1, "write", "rung1")], waves={"write": {"rung1": {"model": "m"}}},
    )
    runner = workflow.Run(job, Decimal("5"))
    runner.originals = {"a.py": b"x = 1\n"}
    assert runner.already_met({}) is False
    assert runner.attempt("rung1", {"status": "unchanged", "edits": [], "reason": "r"}) is False
    runner.stages.append(dict(stage="build", name="plain", exit=1))
    runner.stages.append(dict(stage="build", name="odd", exit=-200))
    with pytest.raises(workflow.Stop) as launcher:
        runner.account("write", 1, ["rung1"], "m", Decimal("1"), status)
    runner.finish(launcher.value.code, str(launcher.value))
    text = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")

    assert f"| Build | rung1 | Exit {killed} |" in text
    assert f"write/1 launcher exit {killed}. See launch.log" in text
    assert f"| 1 | m | Failed: check exit {killed} |" in text
    assert f"The reader said no change is needed. The check exited {killed} on the untouched files" in text
    assert f"The check exited {killed} on the untouched files before any paid call." in text
    # Ordinary exits, and negative codes that are no signal, keep their wording.
    assert "| Build | plain | Exit 1 |" in text
    assert "| Build | odd | Exit -200 |" in text
    # Text that --reuse compares byte for byte is unchanged.
    assert runner.candidates["rung1"]["failure"] == f"check exit {status}"
    assert runner.brief["reader_verdict"] == f"unchanged, but the check exited {status} on the untouched files"

    reply = dict(status="clear", input=1, expected=1, observed=1, file="a.py", line=1, quote="x = 1", reason="r")
    runner.copies["w1"] = runner.originals
    runner.candidates["w1"] = {"proposal": {}, "eligible": False}
    monkeypatch.setattr(runner, "ask", lambda wave, data: {"w1": reply})
    with pytest.raises(workflow.Stop) as witness:
        runner.challenge(["w1"], False)
    assert str(witness.value) == f"witness blocked w1, exit {killed}"

    monkeypatch.setattr(workflow, "cannot_run", lambda *args: True)
    with pytest.raises(workflow.Stop) as blocked:
        runner.check_untouched("baseline")
    assert f"(exit {killed})" in str(blocked.value)
