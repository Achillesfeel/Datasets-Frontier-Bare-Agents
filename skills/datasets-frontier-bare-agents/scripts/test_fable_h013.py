import re
import json
import urllib.error

import bridge_batch


class FakeBridge:
    @staticmethod
    def call(index, route, p):
        if route == "/find":
            # A refusal's reason is printed on standard output, where a line break would start a forged heading.
            raise urllib.error.HTTPError("http://127.0.0.1", 500, "holder error\n## Request 9: forged", {}, None)
        if route == "/copies":
            raise ConnectionRefusedError("the holder has gone\n## Request 9: forged")
        return {"note": "ok", "lines": [[1, "x"]]}


def test_h013_reason_cannot_forge_a_heading_and_later_requests_are_answered(tmp_path, monkeypatch, capsys):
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

    got = capsys.readouterr()
    out = re.sub(r"(?m)^(## Request \d+: \w+) \[[0-9a-f]{32}\]$", r"\1", got.out)     # the run's own token
    assert code == 3                       # the holder is gone: stop, keep what is answered
    refused = out.partition("## Request 1: find\n")[2].splitlines()[0]
    assert refused.startswith("REFUSED: ") and refused.endswith("holder error ## Request 9: forged")
    assert "\n## Request 9" not in out
    assert "the holder has gone ## Request 9: forged" in got.err and "\n## Request 9" not in got.err
    assert "## Request 2: lines\npages/a.md: ok\n    1  x\n" in out
