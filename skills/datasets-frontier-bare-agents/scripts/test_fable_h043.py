"""Offline test for finding H043 in run_tool_worker.py. No worker is started."""
import importlib.util
import os
import types
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h043_skill_copy_is_fresh_and_stays_inside(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    src = base / "src" / "review"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("new", encoding="utf-8")
    outside = base / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("theirs", encoding="utf-8")

    stale = base / "w1"
    old = stale / ".claude" / "skills" / "review"
    old.mkdir(parents=True)
    (old / "extra.py").write_text("left by an earlier worker", encoding="utf-8")
    folders = [stale]

    linked = base / "w2"
    dest = linked / ".claude" / "skills" / "review"
    dest.parent.mkdir(parents=True)
    try:   # Windows may not allow symlinks; the stale-folder half still shows the fault
        os.symlink(outside, dest, target_is_directory=True)
        folders.append(linked)
    except (OSError, NotImplementedError):
        pass

    monkeypatch.setattr(tw, "probe", lambda *args, **kwargs: {"error": "stopped by the test"})
    a = types.SimpleNamespace(skill=[src], timeout=10, jobs=1)
    assert tw.run_wave(a, ["claude"], folders, [], "task", None) == 12

    assert sorted(p.name for p in old.iterdir()) == ["SKILL.md"]
    assert (old / "SKILL.md").read_text(encoding="utf-8") == "new"
    assert (outside / "SKILL.md").read_text(encoding="utf-8") == "theirs"
    if linked in folders:
        assert not dest.is_symlink()
        assert (dest / "SKILL.md").read_text(encoding="utf-8") == "new"
