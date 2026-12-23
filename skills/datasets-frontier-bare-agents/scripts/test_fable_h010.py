import json
import sys
import types
import urllib.error

import bridge_batch

DEAD = {"refused": ConnectionRefusedError("holder gone"), "url": urllib.error.URLError("holder gone"),
        "timeout": TimeoutError("holder gone")}


def test_h010_dead_holder_exits_3_and_reasons_are_kept(tmp_path, monkeypatch, capsys):
    asked = []

    def call(index, route, p):
        text = p["text"]
        asked.append(text)
        if text in DEAD:
            raise DEAD[text]
        if text == "http":
            raise urllib.error.HTTPError("http://127.0.0.1", 500, "holder error", {}, None)
        if text in ("why", "stopped"):
            print("reason on stderr", file=sys.stderr)
            sys.exit(2 if text == "why" else 3)
        if text == "code":
            sys.exit("reason in the exit code")
        if text == "warn":
            print("a bridge warning", file=sys.stderr)
        return {"short": {}, "none": None}.get(text, {"places_in_all": 0, "shown": []})

    bridge, req = tmp_path / "bridge.py", tmp_path / "requests.json"
    bridge.write_text("", encoding="utf-8")
    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: types.SimpleNamespace(call=call))

    def run(text):
        asked.clear()
        req.write_text(json.dumps([{"do": "find", "text": t} for t in ("ok", text, "ok")]), encoding="utf-8")
        rc = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(req)])
        got = capsys.readouterr()
        return rc, got.out.split("## Request ")[1:], got.err

    # Every case runs before the assert, so a failure lists each case that is wrong.
    wrong = []
    for text, reason in [(t, "holder gone") for t in DEAD] + [("stopped", "reason on stderr")]:
        rc, parts, err = run(text)
        final = err.partition("is not live, at request 2: ")[2]
        if (rc, len(parts), asked) != (3, 1, ["ok", text]) or "0 places" not in parts[0] or reason not in final:
            wrong.append((text, rc, len(parts), list(asked), err))
    for text, reason in [("http", "holder error"), ("why", "reason on stderr"), ("code", "reason in the exit code"),
                         ("short", "KeyError"), ("none", "REFUSED"), ("warn", "0 places")]:
        rc, parts, err = run(text)
        if (rc, len(parts)) != (0, 3) or reason not in parts[1] or "0 places" not in parts[2]:
            wrong.append((text, rc, parts))
        if text != "warn" and (len(parts) < 2 or "REFUSED: " not in parts[1]):
            wrong.append((text, "not refused", parts))
        if text == "warn" and "a bridge warning" not in err:
            wrong.append((text, "warning lost", err))
    assert wrong == []
