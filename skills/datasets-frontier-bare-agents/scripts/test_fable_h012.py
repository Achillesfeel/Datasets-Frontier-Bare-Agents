"""H012: a REQUESTS.json nested too deeply to parse is a file that is not JSON, so exit 2, not a traceback."""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BATCH = HERE / "bridge_batch.py"


def test_h012_deeply_nested_json_exits_2(tmp_path):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("", encoding="utf-8")
    req = tmp_path / "requests.json"
    req.write_text("[" * 100000, encoding="utf-8")
    r = subprocess.run([sys.executable, str(BATCH), "--bridge", str(bridge), str(tmp_path / "live"), str(req)],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL, check=False)
    err = r.stderr.decode("utf-8", "replace")
    assert r.returncode == 2, err[-500:]
    assert "is not a JSON file it can read" in err
    assert "Traceback" not in err
    assert r.stdout == b""
