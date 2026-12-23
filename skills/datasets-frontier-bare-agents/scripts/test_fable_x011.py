import re
import contextlib
import io
import json
import subprocess

import bridge_batch


def test_x011_timeout_and_oserror_are_refused(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    reqs = tmp_path / "asks.json"
    reqs.write_text(json.dumps([{"do": "ask", "report": "huge"}, {"do": "ask", "report": "fine"},
                                {"do": "ask", "report": "slow"}, {"do": "ask", "report": "fine"}]), encoding="utf-8")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "slow" in cmd:
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        if "huge" in cmd:
            raise OSError(7, "Argument list too long")
        return subprocess.CompletedProcess(cmd, 0, b"the packet\n", b"")

    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: None)
    monkeypatch.setattr(bridge_batch.subprocess, "run", fake_run)
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(reqs)])
    text = re.sub(r"(?m)^(## Request \d+: \w+) \[[0-9a-f]{32}\]$", r"\1", out.getvalue())     # the run's own token
    assert code == 3                       # a hung holder: the last request is not waited for
    assert len(calls) == 3
    assert "## Request 1: ask\nREFUSED:" in text
    assert "## Request 2: ask\nthe packet\n" in text
    assert "## Request 3" not in text
