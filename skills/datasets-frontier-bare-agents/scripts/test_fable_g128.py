import re
import io
import json
import sys
import types

import bridge_batch


def test_g128_unexpected_holder_answer_is_refused(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    reqs = tmp_path / "requests.json"
    reqs.write_text(json.dumps([
        {"do": "lines", "path": "a.md", "first": 1, "last": 1},
        {"do": "find", "text": "arrow"},
        {"do": "ask", "report": "plain words"},
        {"do": "lines", "path": "a.md", "first": 1, "last": 1},
    ]), encoding="utf-8")

    def call(index, route, p):
        if route == "/lines":
            return {"note": "ok", "lines": [[1, "first line"]]}
        if route == "/find":
            return {"hits": []}  # another version: no places_in_all, no shown
        return ["not an object"]  # ask: no packet

    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: types.SimpleNamespace(call=call))
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)

    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(reqs)])

    text = re.sub(r"(?m)^(## Request \d+: \w+) \[[0-9a-f]{32}\]$", r"\1", out.getvalue())     # the run's own token
    assert code == 0
    assert "## Request 1: lines\na.md: ok\n" in text
    assert "## Request 2: find\nREFUSED: the bridge failed: " in text
    assert "## Request 3: ask\nREFUSED: " in text
    assert "## Request 4: lines\na.md: ok\n" in text
