"""Offline test for finding X038 in run_tool_worker.py. No worker is started."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def _folder(tmp_path, name) -> Path:
    folder = tmp_path / name
    (folder / ".claude").mkdir(parents=True)
    # Not a settings file on a case-sensitive file system, and it holds a key besides skillOverrides.
    (folder / ".claude" / "Settings.json").write_text('{"model": "x"}', encoding="utf-8")
    return folder


def test_x038_settings_name_in_another_case_is_grouped_on_case_sensitive_fs(tmp_path, monkeypatch):
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")

    def case_sensitive(first, second):   # as on Linux: .claude/settings.json does not exist beside Settings.json
        raise FileNotFoundError(str(second))

    monkeypatch.setattr(tw.os.path, "samefile", case_sensitive)
    key_a, key_b = tw.skill_set_key(a, []), tw.skill_set_key(b, [])
    assert key_a != a, "Settings.json was parsed as the settings file, so the folder is never grouped"
    assert key_a == key_b and key_a[0] == tmp_path

    # Where the file system ignores case (Windows, macOS) it is the settings file, so the folder stays on its own.
    monkeypatch.setattr(tw.os.path, "samefile", lambda first, second: True)
    assert tw.skill_set_key(a, []) == a
