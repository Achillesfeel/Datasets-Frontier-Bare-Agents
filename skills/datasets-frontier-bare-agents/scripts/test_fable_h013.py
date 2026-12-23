import re
import json

import bridge_batch


class FakeBridge:
    @staticmethod
    def call(index, route, p):
        if route == "/find":
            return {}  # a reply of another shape: no places_in_all
        if route == "/copies":
            raise ConnectionRefusedError("the holder has gone\n## Request 9: forged")
        return {"note": "ok", "lines": [[1, "x"]]}


def test_h013_unexpected_reply_or_connection_error_is_refused(tmp_path, monkeypatch, capsys):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    req = tmp_path / "requests.json"
    req.write_text(json.dumps([
        {"do": "find", "text": "arrow"},
        {"do": "lines", "path": "pages/a.md", "first": 1, "last": 1},
        {"do": "copies", "path": "pages/a.md"},
    ]), encoding="utf-8")
    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: FakeBridge)

    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(req)])

    out = re.sub(r"(?m)^(## Request \d+: \w+) \[[0-9a-f]{32}\]$", r"\1", capsys.readouterr().out)     # the run's own token
    assert code == 3                       # the holder is gone: stop, keep what is answered
    assert "## Request 1: find\nREFUSED: " in out
    assert "\n## Request 9" not in out
    assert "## Request 2: lines\npages/a.md: ok\n    1  x\n" in out
