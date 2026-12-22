import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def _worker(tmp_path, name):
    folder = tmp_path / name
    skill = folder / ".claude" / "skills" / "s"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: s\n---\nDo it.\n", encoding="utf-8")
    return folder


def test_x037_ds_store_keeps_folders_grouped(tmp_path, monkeypatch):
    a, b, c = (_worker(tmp_path, n) for n in ("a", "b", "c"))
    # What Finder leaves behind when a folder is opened on macOS.
    (b / ".claude" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    (b / ".claude" / "skills" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1 other")

    assert tw.skill_set_key(a, ["s"]) == tw.skill_set_key(b, ["s"])

    calls = []

    def fake_listed(cmd, folder, timeout=120):
        calls.append(folder)
        return ["s", "other"]

    monkeypatch.setattr(tw, "listed_skills", fake_listed)
    hidden = tw.discover_hidden(["claude"], [a, b, c], ["s"], 4)
    assert hidden == [["other"], ["other"], ["other"]]
    assert len(calls) == 1   # one claude start for the three identical folders

    # A real difference still gives a folder its own key.
    (c / ".claude" / "skills" / "s" / "notes.md").write_text("extra", encoding="utf-8")
    assert tw.skill_set_key(a, ["s"]) != tw.skill_set_key(c, ["s"])
