import importlib.util
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_x046_macos_skill_names_fold_case(tmp_path, monkeypatch, capsys):
    skills = []
    for parent, name in (("a", "Review"), ("b", "review")):
        folder = tmp_path / parent / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("# skill\n", encoding="utf-8")
        skills += ["--skill", str(folder)]
    argv = ["run_tool_worker.py", "--prompt-file", str(tmp_path / "task.md"), "--dirs", str(tmp_path / "missing"),
            "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1"] + skills
    monkeypatch.setattr(sys, "argv", argv)
    # As on POSIX: normcase changes nothing (on Windows it would lowercase and hide the fault).
    monkeypatch.setattr(tw.os.path, "normcase", lambda s: s)

    # Linux keeps its behaviour: the two names are different folders there, so the run goes on
    # to the next check and stops at the working folder that does not exist (exit 5).
    monkeypatch.setattr(tw.sys, "platform", "linux")
    assert tw.main() == 5
    capsys.readouterr()

    # macOS: both would be copied into one .claude/skills folder, so the launch must be refused.
    monkeypatch.setattr(tw.sys, "platform", "darwin")
    with pytest.raises(SystemExit) as stop:
        tw.main()
    assert stop.value.code == 2
    assert "different --skill folders cannot share a name" in capsys.readouterr().err
