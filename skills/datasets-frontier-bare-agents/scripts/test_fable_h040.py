import importlib.util
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h040_skill_names_differing_only_by_case_are_refused(tmp_path, monkeypatch, capsys):
    for parent, name in (("a", "Review"), ("b", "review")):
        skill = tmp_path / parent / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: review\n---\n", encoding="utf-8")
    # As on macOS, where os.path.normcase returns its argument unchanged.
    monkeypatch.setattr(tw.os.path, "normcase", lambda s: s)
    monkeypatch.setattr(tw.sys, "platform", "darwin")
    # The working folder does not exist, so the current code gets past the name check and returns 5
    # before anything is copied or started.
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(tmp_path / "task.md"), "--dirs", str(tmp_path / "work"),
        "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1",
        "--skill", str(tmp_path / "a" / "Review"), "--skill", str(tmp_path / "b" / "review")])
    with pytest.raises(SystemExit) as stopped:
        tw.main()
    assert stopped.value.code == 2
    assert "different --skill folders cannot share a name" in capsys.readouterr().err
