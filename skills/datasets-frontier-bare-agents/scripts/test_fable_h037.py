"""H037: a worker that cannot be started gives one failed row, not a crash of the whole wave."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h037_removed_folder_gives_a_failed_row(tmp_path, monkeypatch):
    gone = tmp_path / "07"   # never created: stands for a folder removed while it waited
    calls = []

    def no_start(cmd, **kwargs):
        calls.append(kwargs.get("cwd"))
        raise FileNotFoundError(2, "No such file or directory", str(kwargs.get("cwd")))

    monkeypatch.setattr(tw, "run_tree", no_start)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})

    row = tw.run_one(["claude", "-p"], gone, "do the task in {DIR}", 5)

    assert calls == [gone]
    assert row["folder"] == str(gone)
    assert row["ok"] is False
    assert "could not start the worker" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert not gone.exists()   # nothing was written for a worker that never ran
