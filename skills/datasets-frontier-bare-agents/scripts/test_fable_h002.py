import subprocess

import bare

DEEP = "[" * 200000   # nested far past any CPython recursion limit


def test_h002_deeply_nested_output_is_not_json(monkeypatch):
    # the whole output is deeply nested: not JSON, so no limit and no object
    assert bare.limit_hit(None, DEEP) is False
    assert bare._json_object(DEEP) is None
    # one unreadable stream line does not hide the error result on another line
    stream = '{"type": "result", "is_error": true, "result": "usage limit reached"}\n' + DEEP
    assert bare.limit_hit(None, stream) is True
    # probe returns its documented failure result instead of raising
    monkeypatch.setattr(bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, DEEP, ""))
    got = bare.probe(["worker"], env={}, timeout=5)
    assert got["error"].startswith("probe worker failed (exit 1)")
    assert got["limit_hit"] is False
