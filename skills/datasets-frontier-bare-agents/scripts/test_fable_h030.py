import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_h030_bom_settings_are_read(tmp_path):
    folder = tmp_path / "work"
    path = folder / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    before = {"skillOverrides": {"kept": "off", "other": "off"}, "model": "x"}
    # utf-8-sig writes the BOM that PowerShell 5.1 and Notepad put at the start of the file
    path.write_text(json.dumps(before), encoding="utf-8-sig")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    tw.unhide_skills(folder, ["kept"])
    assert json.loads(path.read_text(encoding="utf-8-sig")) == {"skillOverrides": {"other": "off"}, "model": "x"}

    path.write_text(json.dumps(before), encoding="utf-8-sig")
    tw.hide_skills(folder, ["third"])
    assert json.loads(path.read_text(encoding="utf-8-sig")) == {
        "skillOverrides": {"kept": "off", "other": "off", "third": "off"}, "model": "x"}
