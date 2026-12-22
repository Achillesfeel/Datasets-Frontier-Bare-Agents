"""Offline test: a probe reply that is not a result with a token count is a failed probe, not a load of 0."""
import json
import subprocess

import bare


def test_f008_probe_without_token_count_is_an_error(monkeypatch, tmp_path):
    reply = {}

    def fake_run_tree(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, reply["stdout"], reply["stderr"])

    monkeypatch.setattr(bare, "run_tree", fake_run_tree)

    def run(outer, stderr="", **kwargs):
        reply.update(stdout=json.dumps(outer), stderr=stderr)
        return bare.probe(["claude"], env={}, timeout=5, cwd=tmp_path, **kwargs)

    # The finding's own two examples.
    got = run({})
    assert "error" in got and "input_tokens" not in got and got["limit_hit"] is False
    limited = {"type": "error", "error": {"type": "rate_limit_error"}}
    got = run(limited)
    assert "error" in got and "input_tokens" not in got and got["limit_hit"] is True

    assert run({"type": "error", "error": {"type": "api_error"}})["limit_hit"] is False
    assert run({}, stderr="usage limit reached")["limit_hit"] is True

    # Usage that is missing, of the wrong type, or only partly readable.
    for usage in (None, "none", [1], {}, {"input_tokens": "n/a"}, {"input_tokens": [5]},
                  {"input_tokens": float("inf")}, {"input_tokens": 3, "cache_read_input_tokens": "n/a"}):
        outer = {"type": "result", "subtype": "success", "usage": usage}
        assert bare.load_tokens(outer) == 0, usage
        got = run(outer)
        assert "error" in got and "input_tokens" not in got, usage
        assert got["limit_hit"] is False

    # A read callback that returns an event other than the result.
    event = {"type": "assistant", "usage": {"input_tokens": 5}}
    got = run(event, read=lambda stdout: event)
    assert "error" in got and "input_tokens" not in got

    # An error event inside a longer stream may have been retried, so it still does not count as a limit.
    good = {"type": "result", "subtype": "success", "total_cost_usd": 0.01,
            "usage": {"input_tokens": 3, "cache_read_input_tokens": 40}}
    assert bare.limit_hit("", json.dumps(limited) + "\n" + json.dumps(good)) is False

    assert run(good) == {"input_tokens": 43, "cost_usd": 0.01}
    assert run({"usage": {"input_tokens": 7}}) == {"input_tokens": 7, "cost_usd": None}
