"""Offline checks for strict response parsing, accounting and worker discovery."""
import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

import workflow
import run_oneshot
import run_tool_worker


def test_unambiguous_answer():
    assert run_oneshot.parse_answer('{"a":1}', []) == {"a": 1}
    for raw in ['{"a":1,"a":2}', '{"a":1e999}', '{"a":NaN}', '~~~\n{"a":1}']:
        assert run_oneshot.parse_answer(raw, []) is None


def test_receipt_duplicate_stops_and_reserves(tmp_path):
    run = workflow.Run(SimpleNamespace(output=tmp_path), Decimal("10"))
    folder = tmp_path / "write/1/answers"
    folder.mkdir(parents=True)
    row = json.dumps({"ok": True, "cost_usd": .13, "packet": "writer.md"})
    (folder / "results.jsonl").write_text((row + "\n") * 2)
    (folder / "probes.jsonl").write_text('{"ok":true,"cost_usd":0.01}')
    with pytest.raises(ValueError, match="receipt"):
        run.account("write", 1, ["writer"], "example", Decimal("1"), 0)
    assert run.spent == Decimal(".14")
    assert run.reserved == Decimal(".13")


def test_per_folder_discovery_and_failure(monkeypatch, tmp_path):
    dirs = [tmp_path / n for n in ("one", "two", "three")]
    monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: ["keep", d.name])
    assert run_tool_worker.discover_hidden([], dirs, ["keep"], 2) == [["one"], ["two"], ["three"]]
    with pytest.raises(ValueError, match="not found"):
        run_tool_worker.discover_hidden([], dirs, ["absent"], 2)
