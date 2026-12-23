"""Offline tests for bridge_batch.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_bridge_batch.py
"""
import json
import re
import subprocess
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


def test_f010_stderr_reason_is_reported(tmp_path, capsys):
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

    # main() cuts this message itself, so main() is run: the reason must be in what it prints.
    requests = tmp_path / "requests.json"
    requests.write_text(json.dumps([{"do": "copies", "path": "3"}]), encoding="utf-8")
    assert bridge_batch.main(["--bridge", str(bridge), str(tmp_path), str(requests)]) == 3
    report = capsys.readouterr().err.strip().splitlines()[-1]
    assert "not live, at request 1: " in report and report.endswith("error: the reason it gave"), report

    # A reason on standard output is still the one quoted.
    assert fail(bridge_batch.Refused, 4) == "the bridge exited 4: reason on stdout"


def test_f011_runs_without_docstring(tmp_path):
    """python -OO leaves __doc__ as None; the tool must still load, run and report a usage error."""
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    requests = tmp_path / "requests.json"
    requests.write_text('[{"do": "delete"}]', encoding="utf-8")

    def run(*args):   # a real -OO process: a docstring patched out after import misses uses at import time
        r = subprocess.run([sys.executable, "-OO", "-B", bridge_batch.__file__, *args], capture_output=True, text=True,
                           encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL, check=False)
        assert "Traceback" not in r.stderr, r.stderr
        return r.returncode, r.stdout, r.stderr

    code, out, err = run("--bridge", str(bridge), str(tmp_path / "live"), str(requests))
    assert code == 0, err
    assert re.match(r"## Request 1: delete \[[0-9a-f]{32}\]\nREFUSED: ", out)
    code, out, err = run()
    assert code == 2 and "--bridge" in err, err
    code, out, err = run("--help")
    assert code == 0 and "--bridge" in out, err
