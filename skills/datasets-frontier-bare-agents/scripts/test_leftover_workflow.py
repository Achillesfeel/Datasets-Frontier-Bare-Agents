import json
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402

BUDGET = 0.5
WHOLE_BATCH = workflow.PROBE + 2 * Decimal(str(BUDGET))


def make_run(tmp_path, monkeypatch, unreadable, launch):
    settings = dict(model="sonnet", effort="low", budget_usd=BUDGET, instruction="")
    job = SimpleNamespace(
        output=tmp_path / "out",
        root=tmp_path,
        launcher=tmp_path / "never_started.py",
        waves={"write": {"w1": dict(settings), "w2": dict(settings)}},
        jobs=2,
        recipe="quick",
        request="Change a",
        editable=["a.py"],
        brief=None,
        unconfirmed=0,
        ladder=[],
    )
    run = workflow.Run(job, Decimal(100))
    run.originals, run.body = {}, "1: a"
    real = workflow.receipts

    def receipts(path):
        if path.name == unreadable:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(workflow, "receipts", receipts)
    monkeypatch.setattr(workflow, "verify", lambda *args: None)
    monkeypatch.setattr(workflow.subprocess, "run", launch)
    return run


def assert_reserved_once(run):
    assert [call["name"] for call in run.calls] == ["probe", "w1", "w2"]
    assert all(call["cost_usd"] is None and call["missing"] for call in run.calls)
    assert run.reserved == WHOLE_BATCH
    assert run.spent == 0


@pytest.mark.parametrize("unreadable", ["probes.jsonl", "results.jsonl"])
@pytest.mark.parametrize("code", [0, 4])
def test_finished_batch_with_unreadable_receipts_is_reserved(tmp_path, monkeypatch, unreadable, code):
    def finished(*args, **kwargs):
        return SimpleNamespace(returncode=code)

    run = make_run(tmp_path, monkeypatch, unreadable, finished)
    with pytest.raises(PermissionError):
        run.ask("write", {"w1": {}, "w2": {}})
    assert_reserved_once(run)

    assert run.finish(4, "Permission denied") == 4
    result = json.loads((run.out / "result.json").read_text("utf-8"))
    assert result["unknown"] == 3
    assert result["reserved_usd"] == float(WHOLE_BATCH)
    assert len(result["calls"]) == 3
    assert "3 unknown costs" in (run.out / "SUMMARY.md").read_text("utf-8")


@pytest.mark.parametrize("unreadable", ["probes.jsonl", "results.jsonl"])
def test_interrupt_reserves_once_and_stays_an_interrupt(tmp_path, monkeypatch, unreadable):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    run = make_run(tmp_path, monkeypatch, unreadable, interrupted)
    with pytest.raises(KeyboardInterrupt):
        run.ask("write", {"w1": {}, "w2": {}})
    assert_reserved_once(run)
