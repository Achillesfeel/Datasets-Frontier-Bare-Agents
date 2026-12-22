import importlib.util
import os
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_x045_skill_md_wrong_case_is_named(tmp_path, monkeypatch, capsys):
    skill = tmp_path / "myskill"
    skill.mkdir()
    (skill / "skill.md").write_text("# a skill\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    prompt = tmp_path / "task.md"
    prompt.write_text("do it\n", encoding="utf-8")

    real_is_file = Path.is_file

    def strict_is_file(self, *args, **kwargs):
        # Simulate a case-sensitive (POSIX) file system: the name must match a directory entry exactly.
        try:
            if self.name not in os.listdir(self.parent):
                return False
        except OSError:
            return False
        return real_is_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", strict_is_file)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet",
        "--tools", "Bash,Read", "--budget-usd", "1", "--jobs", "1", "--skill", str(skill)])
    with pytest.raises(SystemExit) as stopped:
        tw.main()
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    assert "found skill.md" in err and "exactly SKILL.md" in err
