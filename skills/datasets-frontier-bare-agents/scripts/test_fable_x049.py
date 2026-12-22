import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_x049_alias_only_claude_gets_a_path_hint(tmp_path, monkeypatch, capsys):
    # POSIX condition simulated: claude exists only as a shell alias, so nothing is found on PATH.
    prompt = tmp_path / "task.md"
    prompt.write_text("Do the task in {DIR}.", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet",
        "--tools", "Bash", "--budget-usd", "1", "--jobs", "1"])
    code = tw.main()
    err = capsys.readouterr().err
    assert code == 5
    assert "the claude CLI is not on PATH" in err
    assert "alias" in err, "the message must say that a shell alias does not count"
    assert "~/.local/bin" in err and "~/.claude/local" in err, "the message must name the usual install folders"
