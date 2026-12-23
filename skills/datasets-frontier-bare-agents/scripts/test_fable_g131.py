import json
import subprocess
from types import SimpleNamespace

import bridge_batch


def test_g131_timeout_stops_batch_and_keeps_answers(tmp_path, monkeypatch, capsys):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    req = tmp_path / "requests.json"
    req.write_text(json.dumps([{"do": "find", "text": "arrow"}] * 4), encoding="utf-8")
    timeouts = []

    def fake_run(cmd, **kwargs):
        timeouts.append(kwargs["timeout"])
        if len(timeouts) == 2:
            raise OSError(7, "Argument list too long")
        if len(timeouts) == 3:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        return SimpleNamespace(returncode=0, stdout=f"answer {len(timeouts)}\n".encode(), stderr=b"")

    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: None)
    monkeypatch.setattr(bridge_batch.subprocess, "run", fake_run)

    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(req)])

    said = capsys.readouterr()
    assert code == 3
    assert len(timeouts) == 3  # request 4 does not wait on the hung holder again
    assert all(t > 600 for t in timeouts)  # bridge.py's own 600-second limit gets to fire first
    assert "## Request 1: find" in said.out
    assert "answer 1\n" in said.out
    assert "## Request 2: find" in said.out
    assert "REFUSED: " in said.out and "Argument list too long" in said.out
    assert "not live, at request 3" in said.err
    assert "did not answer" in said.err
