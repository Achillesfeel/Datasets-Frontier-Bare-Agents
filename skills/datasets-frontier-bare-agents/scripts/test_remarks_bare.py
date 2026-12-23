import json
import subprocess
import threading

import pytest

import bare


@pytest.mark.parametrize("text", [
    "    at run (cli.js:429:17)",
    "request took 429 ms",
    "SyntaxError on line 429",
    "received 429 bytes",
    "src/a.c:429: error: expected ';'",
    "OSError: [Errno 122] Disk quota exceeded",
    "you exceeded your disk quota",
    "error: call of overloaded function is ambiguous",
])
def test_ordinary_failure_is_not_a_limit(text):
    assert bare.limit_hit(text, "") is False


@pytest.mark.parametrize("text", [
    'API Error: 429 {"type":"error"}',
    "Error code: 429 - {'error': {}}",
    "Request failed with status code 429",
    "HTTP/1.1 429",
    '{"status": 429}',
    "429 status code (no body)",
    "Too Many Requests (429)",
    "429 Too Many Requests",
    "the server returned 429",
    "RateLimitError: slow down",
    "OverloadedError: try later",
    "API Error: 529 Overloaded",
    '{"type":"overloaded_error"}',
    "You exceeded your current quota",
    "Quota exceeded for requests per minute",
    "insufficient_quota",
    "You've hit your weekly limit",
])
def test_real_limit_is_recognised(text):
    assert bare.limit_hit(text, "") is True


def test_numeric_error_status_in_stdout_is_a_limit():
    out = json.dumps({"type": "result", "is_error": True, "error_status": 429})
    assert bare.limit_hit("", out) is True


class FakeProc:
    pid = 4242
    returncode = None

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


@pytest.mark.skipif(bare.os.name != "nt", reason="the taskkill fallback is Windows only")
@pytest.mark.parametrize("kind", ["stalled", "missing"])
def test_failed_taskkill_still_kills_the_worker(monkeypatch, capsys, kind):
    seen = {}

    def fake_run(args, **kwargs):
        seen.update(kwargs)
        if kind == "stalled":
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout") or 0)
        raise FileNotFoundError("taskkill")

    monkeypatch.setattr(bare.subprocess, "run", fake_run)
    monkeypatch.setattr(bare, "_WARNED", set())
    tree = bare.WorkerTree.__new__(bare.WorkerTree)
    tree.lock = threading.Lock()
    tree.job = None
    tree.proc = FakeProc()
    tree.kill()
    assert seen["timeout"] > 0
    assert tree.proc.killed
    assert "taskkill failed" in capsys.readouterr().err


class FakeTree:
    def __init__(self, error=None):
        self.error = error
        self.killed = False

    def kill(self):
        if self.error is not None:
            raise self.error
        self.killed = True


def test_one_failing_tree_does_not_spare_the_others(monkeypatch):
    bad, good = FakeTree(RuntimeError("cannot stop")), FakeTree()
    monkeypatch.setattr(bare, "LIVE_TREES", [bad, good])
    monkeypatch.setattr(bare, "STOPPING", threading.Event())
    with pytest.raises(RuntimeError, match="cannot stop"):
        bare.kill_all_trees()
    assert good.killed
