"""Offline tests for bare.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_bare.py
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bare  # noqa: E402


def test_f003_429_counts_only_as_a_standalone_number():
    ordinary = (
        "prompt is too long: 214290 tokens > 200000 maximum",
        "prompt is too long: 214,429 tokens > 200,000 maximum",
        "(node:14298) [DEP0040] DeprecationWarning: punycode is deprecated",
        "request req_011CV429ab failed",
        "stopped after 4290ms",
    )
    for text in ordinary:
        stdout = json.dumps({"type": "result", "is_error": True, "result": text})
        assert not bare.limit_hit(text, ""), text
        assert not bare.limit_hit("", stdout), text

    limits = (
        "429",
        "API Error: 429 Too Many Requests",
        "API Error (status=429).",
        "The server answered 429.",
        '{"status":429,"message":"slow down"}',
        "error_429",
        "usage limit",
        "quota exceeded",
    )
    for text in limits:
        stdout = json.dumps({"type": "result", "is_error": True, "result": text})
        assert bare.limit_hit(text, ""), text
        assert bare.limit_hit("", stdout), text
    assert bare.limit_hit("", json.dumps({"type": "assistant", "error_status": 429}))


# Offline test: a load-check probe whose worker cannot be started reports an error instead of raising.
def test_f007_probe_reports_a_worker_that_cannot_start(tmp_path):
    env = dict(os.environ)
    missing = tmp_path / "missing"
    cases = (
        ([str(tmp_path / "no-such-claude")], tmp_path),   # the command does not exist
        ([sys.executable, "-c", "pass"], missing),        # the working folder does not exist
    )
    for cmd, cwd in cases:
        result = bare.probe(cmd, env=env, timeout=30, cwd=cwd)
        assert set(result) == {"error", "limit_hit"}
        assert result["error"].startswith("probe worker failed: ")
        assert result["limit_hit"] is False
