import runpy
import sys

import pytest

import workflow

TEXT = '''def check(m):
    import sys
    sys.x053_calls += 1
    assert m["x053_work"].double(2) == 4, "double must still work"
'''


def test_x053_spawn_child_does_not_rerun_check(tmp_path, monkeypatch):
    (tmp_path / "x053_work.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
    # Assembled exactly as draft_check does for the function form.
    script = workflow.LOADER.replace("@FILES@", ascii(["x053_work.py"])) + TEXT.strip() + workflow.CALL
    path = tmp_path / "CHECK.draft.py"
    path.write_text(script, encoding="utf-8")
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
