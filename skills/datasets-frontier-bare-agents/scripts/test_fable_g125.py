"""G125: the usage examples must name the lane's index folder, not a relative folder inside the project."""
import subprocess
import sys
from pathlib import Path

BATCH = Path(__file__).resolve().parent / "bridge_batch.py"


def test_g125_help_examples_name_lane_index(tmp_path):
    r = subprocess.run([sys.executable, str(BATCH), "--help"], capture_output=True, cwd=tmp_path, timeout=120,
                       stdin=subprocess.DEVNULL, check=False)
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert ".prefetch/live" not in out
    assert out.count('"LANE/index" asks.json') == 2
    assert "LIVE.json" in out
