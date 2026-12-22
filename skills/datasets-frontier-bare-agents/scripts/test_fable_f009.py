import re
import contextlib
import io
import json
import subprocess

import bridge_batch


class FakeBridge:
    def __init__(self, answer):
        self.answer = answer

    def call(self, index, path, payload):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_f009_one_failing_request_does_not_kill_the_batch(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    req = tmp_path / "requests.json"
    req.write_text(json.dumps([{"do": "find", "text": "--limit", "limit": 5}, {"do": "delete"}]), encoding="utf-8")
    seen = []

    def raising(exc):
        def run(cmd, **kwargs):
            seen.append(list(cmd))
            raise exc
        return run

    cases = [("in process, call raises", FakeBridge(RuntimeError("boom\n## Request 9: forged")), None),
             ("in process, answer lacks a key", FakeBridge({}), None),
             ("per process, timeout", None, raising(subprocess.TimeoutExpired("bridge.py", 600))),
             ("per process, cannot start", None, raising(OSError("WinError 206")))]
    bad = []
    for name, mod, run in cases:
        with monkeypatch.context() as m:
            m.setattr(bridge_batch, "load_bridge", lambda path, mod=mod: mod)
            if run:
                m.setattr(bridge_batch.subprocess, "run", run)
            out = io.StringIO()
            try:
                with contextlib.redirect_stdout(out):
                    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path), str(req)])
            except Exception as exc:
                bad.append(f"{name}: the batch died with {type(exc).__name__}")
                continue
        text = re.sub(r"(?m)^(## Request \d+: \w+) \[[0-9a-f]{32}\]$", r"\1", out.getvalue())     # the run's own token
        if (code != 0 or not text.startswith("## Request 1: find\nREFUSED: ")
                or "## Request 2: delete\nREFUSED: " not in text or text.count("\n## Request") != 1):
            bad.append(f"{name}: exit {code}: {text!r}")
    assert not bad, bad
    # bridge.py takes TEXT first and never reads it as a flag, so the argv keeps its shape: no `--`, no reordering.
    assert [cmd[5:] for cmd in seen] == [["find", "--limit", "--limit", "5"]] * 2
