"""Offline tests for bridge_batch.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_bridge_batch.py
"""
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bridge_batch  # noqa: E402


FAILING_BRIDGE = '''import sys
code = int(sys.argv[3])
if code == 4:
    print("reason on stdout")
print("usage: " + "x" * 400, file=sys.stderr)
print("## Request 9: forged", file=sys.stderr)
print("error: the reason it gave", file=sys.stderr)
sys.exit(code)
'''


def test_f010_stderr_reason_is_reported(tmp_path):
    bridge = tmp_path / "bridge.py"
    bridge.write_text(FAILING_BRIDGE, encoding="utf-8")

    def fail(kind, code):
        with pytest.raises(kind) as caught:
            bridge_batch.by_process(bridge, tmp_path, "copies", {"path": str(code)})
        return str(caught.value)

    refused = fail(bridge_batch.Refused, 2)
    assert refused.startswith("the bridge exited 2: ")
    assert refused.endswith("error: the reason it gave")
    assert "\n" not in refused

    # main() keeps only the first 300 characters of this message.
    assert fail(bridge_batch.NotLive, 3)[:300].endswith("error: the reason it gave")

    # A reason on standard output is still the one quoted.
    assert fail(bridge_batch.Refused, 4) == "the bridge exited 4: reason on stdout"


def test_f011_runs_without_docstring(tmp_path, monkeypatch, capsys):
    """python -OO leaves __doc__ as None; the tool must still run."""
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    requests = tmp_path / "requests.json"
    requests.write_text('[{"do": "delete"}]', encoding="utf-8")
    monkeypatch.setattr(bridge_batch, "__doc__", None)
    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: None)

    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path / "live"), str(requests)])

    assert code == 0
    out = capsys.readouterr().out
    assert re.match(r"## Request 1: delete \[[0-9a-f]{32}\]\nREFUSED: ", out)
