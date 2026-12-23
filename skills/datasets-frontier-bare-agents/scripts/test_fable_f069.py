import json
import os
import shutil
import subprocess
import types

import pytest

import run_tool_worker as tw

DONE = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                   "num_turns": 1, "stop_reason": "end_turn"})
NAMES = ("result.json", "stderr.txt")


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("kind", ["hard", "symlink", "folder", "own", "surrogate"])
def test_f069_result_files_are_new_files(tmp_path, monkeypatch, kind, late):
    folder, outside = tmp_path / "work", tmp_path / "outside"
    folder.mkdir()
    outside.mkdir()
    for name in NAMES:
        (outside / name).write_text("keep", encoding="utf-8")
    if kind == "symlink":
        try:
            (tmp_path / "try").symlink_to(outside / NAMES[0])
        except OSError:
            pytest.skip("this account cannot make symlinks")
    todo = [kind]

    def worker(cmd, **kw):
        act = todo.pop() if todo else None
        if act == "folder":
            folder.rename(tmp_path / "moved")
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(outside), str(folder))
            else:
                folder.symlink_to(outside, target_is_directory=True)
        for name in NAMES:
            if act == "hard":
                os.link(outside / name, folder / name)
            elif act == "symlink":
                (folder / name).symlink_to(outside / name)
            elif act == "own":
                (folder / name).write_text("mine", encoding="utf-8")
        stderr = "warn \ud83d" if kind == "surrogate" else "warn"
        if late:
            raise subprocess.TimeoutExpired(cmd, 5, output="", stderr=stderr)
        return types.SimpleNamespace(stdout=DONE + "\n", stderr=stderr, returncode=0)

    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    monkeypatch.setattr(tw, "run_tree", worker)
    row = tw.run_one(["claude"], folder, "task", 5)
    assert [(outside / name).read_text(encoding="utf-8") for name in NAMES] == ["keep", "keep"]
    if kind == "folder":
        assert row["ok"] is False and "could not write its result files" in row["error"]
        return
    assert row["ok"] is (not late) and "could not write" not in str(row["error"])
    assert json.loads((folder / "result.json").read_text(encoding="utf-8"))["is_error"] is late
    assert (folder / "stderr.txt").read_text(encoding="utf-8").startswith("warn")
    if kind == "own":
        tw.run_one(["claude"], folder, "task", 5)   # the launcher's own earlier files are not kept aside
        assert [p.read_text(encoding="utf-8") for p in folder.glob("worker-*")] == ["mine", "mine"]
    if kind == "surrogate":
        monkeypatch.setattr(tw, "folder_marks", lambda f, real=tw.folder_marks: (real(f), shutil.rmtree(f))[0])
        row = tw.run_one(["claude"], folder, "task", 5)   # the folder is gone by the time of the write
        assert row["ok"] is False and "could not write its result files" in row["error"]
