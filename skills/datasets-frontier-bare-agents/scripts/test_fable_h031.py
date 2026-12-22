import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)

BOM = b"\xef\xbb\xbf"


def test_h031_hide_skills_reads_bom_and_names_a_non_object_file(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()

    # A settings file saved with a UTF-8 BOM is read, and its overrides are kept.
    path.write_bytes(BOM + json.dumps({"skillOverrides": {"old": "off"}}).encode("utf-8"))
    tw.hide_skills(tmp_path, ["extra"])
    assert json.loads(path.read_text(encoding="utf-8")) == {"skillOverrides": {"old": "off", "extra": "off"}}

    # unhide_skills reads the same BOM file.
    path.write_bytes(BOM + json.dumps({"skillOverrides": {"kept": "off", "old": "off"}}).encode("utf-8"))
    tw.unhide_skills(tmp_path, ["kept"])
    assert json.loads(path.read_text(encoding="utf-8")) == {"skillOverrides": {"old": "off"}}

    # Valid JSON that is not an object gives a ValueError naming the file (which run_wave reports), not AttributeError.
    for text in ("[]", "null", json.dumps({"skillOverrides": ["a"]})):
        path.write_text(text, encoding="utf-8")
        with pytest.raises(ValueError) as caught:
            tw.hide_skills(tmp_path, ["extra"])
        assert str(path) in str(caught.value)
        assert path.read_text(encoding="utf-8") == text   # left as it was
