import importlib.util
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h041_same_folder_two_spellings_refused(tmp_path, monkeypatch, capsys):
    # Stand-in for a case-insensitive POSIX volume: resolve() leaves two spellings of one folder different.
    # Here the second spelling goes through "x/..", which works on every file system.
    (tmp_path / "A").mkdir()
    (tmp_path / "x").mkdir()
    prompt = tmp_path / "task.md"
    prompt.write_text("do the task in {DIR}", encoding="utf-8")
    first = tmp_path / "A"
    second = tmp_path / "x" / ".." / "A"
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self.absolute())
    assert first.resolve() != second.resolve() and first.stat().st_ino == second.stat().st_ino
    # No worker can start: main stops at the missing CLI (exit 5) if the folder check lets the pair through.
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(first), str(second),
        "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1"])
    with pytest.raises(SystemExit) as exc:
        tw.main()
    assert exc.value.code == 2
    assert "give each worker a different folder" in capsys.readouterr().err
