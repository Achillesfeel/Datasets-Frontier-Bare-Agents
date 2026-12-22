import importlib.util
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_x028_missing_claude_gives_error_row(tmp_path):
    packet = tmp_path / "p.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    out = tmp_path / "p.answer.md"
    # A real launch of an executable that does not exist: the operating system refuses it with an OSError.
    cmd = [str(tmp_path / "no-such-claude"), "-p"]
    row = ro.run_one(cmd, dict(os.environ), "Do the task.", packet, out, 30)
    assert row["ok"] is False
    assert row["error"].startswith("cannot run claude:")
    assert row["packet"] == str(packet)
    assert not out.exists()
