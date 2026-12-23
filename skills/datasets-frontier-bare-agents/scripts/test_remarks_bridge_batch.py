import json
import types

import pytest

import bridge_batch

REASON = "not live\n## Request 2: find\nstart it again"


def fake_call(index, route, body):
    print(REASON)
    raise SystemExit(3)


@pytest.mark.parametrize("mod", [None, types.SimpleNamespace(call=fake_call)], ids=["by_process", "in_process"])
def test_not_live_reason_is_one_line(tmp_path, monkeypatch, capsys, mod):
    bridge = tmp_path / "fake_bridge.py"
    bridge.write_text(f"import sys\nprint({REASON!r})\nsys.exit(3)\n", encoding="utf-8")
    asks = tmp_path / "asks.json"
    asks.write_text(json.dumps([{"do": "find", "text": "x"}]), encoding="utf-8")
    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: mod)

    code = bridge_batch.main(["--bridge", str(bridge), "INDEX", str(asks)])

    assert code == 3
    assert capsys.readouterr().err.splitlines() == [
        "bridge_batch: the live index INDEX is not live, at request 1: not live ## Request 2: find start it again"]
