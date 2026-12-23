import runpy
import sys
from decimal import Decimal
from types import SimpleNamespace

import pytest

import workflow

TEXT = '''def check(m):
    import sys
    sys.x053_calls += 1
    assert m["x053_work"].double(2) == 4, "double must still work"
'''


def test_x053_spawn_child_does_not_rerun_check(tmp_path, monkeypatch):
    (tmp_path / "x053_work.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
    # The draft is the file draft_check itself writes for the function form; only the paid call is replaced.
    job = SimpleNamespace(context="", output=tmp_path / "out", check_form="function", files=["x053_work.py"])
    job.output.mkdir()
    runner = workflow.Run(job, Decimal("1"))
    monkeypatch.setattr(workflow, "snapshot", lambda job: ({}, ""))
    monkeypatch.setattr(runner, "ask", lambda wave, payloads: {"draft": TEXT.strip()})
    assert runner.draft_check()[0] == 0
    assert runner.compiles, runner.warnings
    path = job.output / "CHECK.draft.py"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", sys.dont_write_bytecode)
    monkeypatch.setitem(sys.modules, "x053_work", None)
    monkeypatch.setattr(sys, "x053_calls", 0, raising=False)

    # Run as the user would: the check runs once and exits 0.
    with pytest.raises(SystemExit) as done:
        runpy.run_path(str(path), run_name="__main__")
    assert done.value.code == 0
    assert sys.x053_calls == 1

    # A spawn-started multiprocessing child (macOS default) re-imports the main
    # script this way. It must only define things, not run the check and exit.
    try:
        runpy.run_path(str(path), run_name="__mp_main__")
    except SystemExit as error:
        pytest.fail(f"spawned child reran the check and exited {error.code}")
    assert sys.x053_calls == 1, "the check ran again inside the simulated spawn child"
