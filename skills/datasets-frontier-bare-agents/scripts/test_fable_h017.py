import pytest

import flow_io


def test_h017_deep_nesting_raises_valueerror(tmp_path):
    deep = "[" * 100000
    bare = tmp_path / "bare.json"
    bare.write_text(deep, encoding="utf-8")
    fenced = tmp_path / "fenced.json"
    fenced.write_text("```json\n" + deep + "\n```", encoding="utf-8")
    with pytest.raises(ValueError):
        flow_io.parse_reply(bare)
    with pytest.raises(ValueError):
        flow_io.parse_reply(fenced)
    with pytest.raises(ValueError):
        flow_io.load(bare)
    # Ordinary replies still parse.
    good = tmp_path / "good.json"
    good.write_text('{"status": "unchanged", "edits": [], "reason": "ok"}', encoding="utf-8")
    assert flow_io.parse_reply(good)["status"] == "unchanged"
