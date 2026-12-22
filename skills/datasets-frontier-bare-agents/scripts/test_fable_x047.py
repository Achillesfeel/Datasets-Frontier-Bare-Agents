"""X047: one folder given under two spellings must not get two workers."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


class SpellingPath(type(Path())):
    """Behaves as a path does on macOS: resolve() keeps the typed spelling and comparison is exact."""

    def resolve(self, strict=False):
        return type(self)(os.path.abspath(str(self)))

    def __eq__(self, other):
        return isinstance(other, Path) and str(self) == str(other)

    def __hash__(self):
        return hash(str(self))


def test_x047_same_folder_two_spellings(tmp_path, monkeypatch, capsys):
    (tmp_path / "Job1").mkdir()
    if not (tmp_path / "job1").is_dir():
        pytest.skip("needs a case-insensitive file system, as on a default macOS or Windows volume")
    prompt = tmp_path / "task.md"
    prompt.write_text("do the task in {DIR}", encoding="utf-8")
    monkeypatch.setattr(tw, "Path", SpellingPath)
    # If the check lets the two spellings through, main stops here with 5 instead of starting workers.
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt),
        "--dirs", str(tmp_path / "Job1"), str(tmp_path / "job1"),
        "--model", "sonnet", "--tools", "Bash", "--budget-usd", "1", "--jobs", "1"])
    with pytest.raises(SystemExit) as stopped:
        tw.main()
    assert stopped.value.code == 2
    assert "give each worker a different folder" in capsys.readouterr().err
