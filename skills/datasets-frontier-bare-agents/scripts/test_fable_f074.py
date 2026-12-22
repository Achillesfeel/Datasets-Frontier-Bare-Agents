import json
import os
import sys
from pathlib import Path

import pytest

import run_tool_worker as tw


@pytest.mark.parametrize("kind", ["missing_parent", "directory", "read_only", "usable"])
def test_f074_out_is_opened_once_before_any_copy_or_spend(tmp_path, monkeypatch, capsys, kind):
    work, skill, prompt = tmp_path / "work", tmp_path / "skill", tmp_path / "task.md"
    work.mkdir()
    skill.mkdir()
    (skill / "SKILL.md").write_text("A skill", encoding="utf-8")
    prompt.write_text("Do the task", encoding="utf-8")
    out = tmp_path / "logs" / "live.jsonl" if kind == "missing_parent" else tmp_path / "live.jsonl"
    if kind == "directory":
        out.mkdir()
    if kind == "read_only":
        out.write_text("", encoding="utf-8")
        out.chmod(0o444)
        if os.access(out, os.W_OK):
            pytest.skip("this user can write read-only files")
    events, real_open = [], Path.open

    def spy_open(self, *args, **kwargs):
        if self == out:
            events.append("open")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy_open)
    monkeypatch.setattr(tw, "discover_hidden", lambda *args: events.append("discover") or [[]])
    monkeypatch.setattr(tw, "probe", lambda *args: events.append("probe") or {"input_tokens": 1, "cost_usd": 0.01})
    monkeypatch.setattr(tw, "run_one", lambda cmd, folder, *args: {"folder": str(folder), "ok": True, "cost_usd": 0})
    monkeypatch.setattr(tw, "guard_hooks", lambda: [])
    monkeypatch.setattr(tw.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "haiku", "--skill", str(skill),
        "--tools", "Read", "--budget-usd", "1", "--jobs", "1", "--pulse-seconds", "0", "--out", str(out)])
    try:
        code = tw.main()
    except OSError as exc:
        code = exc
    if kind == "usable":
        assert code == 0 and events == ["open", "discover", "probe"]
        assert tw.main() == 0   # a second launch appends to the existing file
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        assert [row["folder"] for row in rows] == [str(work.resolve())] * 2
    else:
        assert events == ["open"], "discovery or the paid probe ran before --out was checked"
        assert code == 4 and "--out" in capsys.readouterr().err
        assert not (work / ".claude").exists()
