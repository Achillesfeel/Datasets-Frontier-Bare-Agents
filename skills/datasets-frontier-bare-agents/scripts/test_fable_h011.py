import re
import io
import json
import subprocess
import sys

import bridge_batch


def test_h011_bridge_timeout_or_oserror_is_refused(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    req = tmp_path / "requests.json"
    req.write_text(json.dumps([{"do": "find", "text": "arrow"}] * 4), encoding="utf-8")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        n = len(calls)
        if n == 4:
            raise subprocess.TimeoutExpired(cmd, 600)
        if n == 3:
            raise OSError(7, "Argument list too long")
        return subprocess.CompletedProcess(cmd, 0, b"answer %d\n" % n, b"")

    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: None)
    monkeypatch.setattr(bridge_batch.subprocess, "run", fake_run)

    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(req)])

    text = re.sub(r"(?m)^(## Request \d+: \w+) \[[0-9a-f]{32}\]$", r"\1", out.getvalue())     # the run's own token
    assert code == 3                       # the holder hangs: stop, keep what is answered
    assert len(calls) == 4
    assert "## Request 1: find\nanswer 1\n" in text
    assert "## Request 2: find\nanswer 2\n" in text
    assert "## Request 3: find\nREFUSED: " in text
    assert "## Request 4" not in text
