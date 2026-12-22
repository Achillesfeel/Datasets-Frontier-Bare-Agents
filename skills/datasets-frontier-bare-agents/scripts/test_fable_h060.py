from decimal import Decimal
from types import SimpleNamespace

import pytest

import workflow


def test_h060_rung_interrupted_during_check(tmp_path, monkeypatch):
    job = SimpleNamespace(
        output=tmp_path / "out",
        ladder=[(1, "write", "rung1")],
        waves={"write": {"rung1": {"model": "m"}}},
        editable=["a.py"],
        timeout=60,
    )
    run = workflow.Run(job, Decimal("1"))
    run.originals = {"a.py": b"x = 1\n"}
    run.calls.append(dict(stage="write", batch=1, name="rung1", cost_usd=0.01, reserved_usd=0))

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(workflow, "apply_lines", lambda originals, editable, reply: {"a.py": b"x = 2\n"})
    monkeypatch.setattr(workflow, "patch", lambda originals, files: "diff")
    monkeypatch.setattr(workflow, "build", interrupted)

    with pytest.raises(KeyboardInterrupt):
        run.attempt("rung1", {"status": "fix", "edits": [], "reason": "r"})

    row = run.rungs()[0]
    assert "failure" not in row
    assert row["outcome"] == "interrupted"
