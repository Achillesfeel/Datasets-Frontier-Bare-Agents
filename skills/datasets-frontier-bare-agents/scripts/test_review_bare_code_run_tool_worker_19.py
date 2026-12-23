"""Review items C199-C209 in run_tool_worker.py: each test fails on the code before its fix.

Behavioural tests. Disk-full is modelled by a file whose write raises after a real open (which truncates, as on a
full disk). No worker and no model is started: run_tree, run_all and shutil.which are replaced.
"""
import errno
import importlib.util
import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)

REAL_OPEN = io.open


def full_disk(monkeypatch):
    """Every file opened for writing opens for real (so "w" truncates) and then fails on its first write."""
    def fake(file, mode="r", *args, **kwargs):
        f = REAL_OPEN(file, mode, *args, **kwargs)
        if any(c in mode for c in "wxa+"):
            def write(text):
                raise OSError(errno.ENOSPC, "No space left on device")
            f.write = write
        return f
    monkeypatch.setattr(io, "open", fake)                    # Path.write_text and os.fdopen
    monkeypatch.setattr(tw, "open", fake, raising=False)     # the module's own open(...)


def result_event(**more) -> str:
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                       "session_id": "s-1", "total_cost_usd": 0.01, "stop_reason": "end_turn"} | more)


# C199

def test_c199_relative_dirs_exclude_memory_files_above_the_launch_folder(tmp_path, monkeypatch):
    launch = tmp_path / "top" / "launch"
    (launch / "work" / "x").mkdir(parents=True)
    monkeypatch.chdir(launch)
    found = tw.ancestor_excludes([Path("work/x")])
    print("PROOF_REACHED", flush=True)
    assert (tmp_path.resolve() / "top" / "CLAUDE.md").as_posix() in found
    assert all(Path(p).is_absolute() for p in found)


def test_c199_a_worker_folder_keeps_its_own_memory_files(tmp_path):
    outer, inner = tmp_path / "work", tmp_path / "work" / "a"
    inner.mkdir(parents=True)
    found = tw.ancestor_excludes([outer, inner])
    print("PROOF_REACHED", flush=True)
    inside = [p for p in found if Path(p).is_relative_to(outer.resolve())]
    assert inside == []
    assert (tmp_path.resolve() / "CLAUDE.md").as_posix() in found


# C200

@pytest.mark.parametrize("raw", [b"", b'{"skillOverrides": {"kept": "of', "{}".encode("utf-16")],
                         ids=["empty", "half-written", "utf-16"])
@pytest.mark.parametrize("call", ["hide", "unhide"])
def test_c200_unreadable_settings_name_the_file(tmp_path, raw, call):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_bytes(raw)
    with pytest.raises(ValueError) as caught:
        tw.hide_skills(tmp_path, ["x"]) if call == "hide" else tw.unhide_skills(tmp_path, ["kept"])
    print("PROOF_REACHED", flush=True)
    assert str(path) in str(caught.value)
    assert path.read_bytes() == raw   # left as it was


def test_c200_unhide_names_a_settings_file_that_is_not_an_object(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text("[]", encoding="utf-8")
    print("PROOF_REACHED", flush=True)
    with pytest.raises(ValueError) as caught:
        tw.unhide_skills(tmp_path, ["kept"])
    assert str(path) in str(caught.value)


# C201

@pytest.mark.parametrize("call", ["hide", "unhide"])
def test_c201_full_disk_leaves_the_folder_settings_whole(tmp_path, monkeypatch, call):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    kept = {"permissions": {"deny": ["Bash(rm:*)"]}, "skillOverrides": {"kept": "off"}}
    path.write_text(json.dumps(kept), encoding="utf-8")
    full_disk(monkeypatch)
    with pytest.raises(OSError):
        tw.hide_skills(tmp_path, ["x"]) if call == "hide" else tw.unhide_skills(tmp_path, ["kept"])
    monkeypatch.undo()
    print("PROOF_REACHED", flush=True)
    assert json.loads(path.read_text(encoding="utf-8")) == kept
    assert os.listdir(path.parent) == ["settings.json"]   # no temporary file left behind


def test_c201_settings_are_still_written_and_keep_other_settings(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    tw.hide_skills(tmp_path, ["x"])   # no .claude yet
    assert json.loads(path.read_text(encoding="utf-8")) == {"skillOverrides": {"x": "off"}}
    path.write_text(json.dumps({"hooks": {}, "skillOverrides": {"x": "off", "y": "off"}}), encoding="utf-8")
    tw.unhide_skills(tmp_path, ["x"])
    assert json.loads(path.read_text(encoding="utf-8")) == {"hooks": {}, "skillOverrides": {"y": "off"}}
    assert path.read_text(encoding="utf-8").endswith("}\n")
    assert os.listdir(path.parent) == ["settings.json"]


# C202

def test_c202_turn_count_inference_also_counts_the_tool_calls():
    stdout = result_event(num_turns=5, permission_denials=[{"tool_name": "Bash", "tool_use_id": "t1"}])
    outer, info = tw.worker_result(stdout)
    print("PROOF_REACHED", flush=True)
    assert info["refusals_inferred"] is True and info["refused"] == 1
    assert info["tool_calls"] == 4   # 3 taken as worked + 1 refused, as the row's own refusal count says


# C203

def test_c203_failed_write_keeps_the_earlier_result_file(tmp_path, monkeypatch):
    (tmp_path / "result.json").write_text('{"result": "earlier"}', encoding="utf-8")
    before = tw.folder_marks(tmp_path)
    full_disk(monkeypatch)
    with pytest.raises(OSError):
        tw.save_files(tmp_path, {"result.json": '{"result": "new"}'}, before)
    monkeypatch.undo()
    print("PROOF_REACHED", flush=True)
    assert os.listdir(tmp_path) == ["result.json"]   # no cut-off file and no temporary file
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_c203_save_files_still_replaces_and_never_writes_through_a_link(tmp_path):
    folder, outside = tmp_path / "w", tmp_path / "outside.json"
    folder.mkdir()
    outside.write_text("outside", encoding="utf-8")
    (folder / "stderr.txt").write_text("old", encoding="utf-8")
    try:
        os.symlink(outside, folder / "result.json")
    except OSError:
        (folder / "result.json").write_text("old", encoding="utf-8")   # no right to make links here
    tw.save_files(folder, {"result.json": "new", "stderr.txt": "new err"}, tw.folder_marks(folder))
    assert (folder / "result.json").read_text(encoding="utf-8") == "new" and not tw._is_link(folder / "result.json")
    assert (folder / "stderr.txt").read_text(encoding="utf-8") == "new err"
    assert outside.read_text(encoding="utf-8") == "outside"
    assert sorted(os.listdir(folder)) == ["result.json", "stderr.txt"]


# C204

def old_files(folder: Path) -> None:
    (folder / "result.json").write_text('{"result": "earlier"}', encoding="utf-8")
    (folder / "stderr.txt").write_text("earlier stderr", encoding="utf-8")


def test_c204_a_started_worker_leaves_no_earlier_result_that_reads_as_current(tmp_path, monkeypatch):
    old_files(tmp_path)
    seen = {}

    def killed_mid_run(cmd, **kwargs):   # the launcher dies here: nothing after run_tree runs
        seen["names"] = sorted(os.listdir(tmp_path))
        raise KeyboardInterrupt

    monkeypatch.setattr(tw, "run_tree", killed_mid_run)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    with pytest.raises(KeyboardInterrupt):
        tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    print("PROOF_REACHED", flush=True)
    assert seen["names"] == ["prev-result.json", "prev-stderr.txt"]
    assert sorted(os.listdir(tmp_path)) == ["prev-result.json", "prev-stderr.txt"]
    assert json.loads((tmp_path / "prev-result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_c204_a_finished_run_removes_what_it_set_aside(tmp_path, monkeypatch):
    old_files(tmp_path)
    (tmp_path / "prev-result.json").write_text("from an interrupted run", encoding="utf-8")
    done = tw.subprocess.CompletedProcess([], 0, result_event(num_turns=1), "")
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: done)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    assert row["ok"] is True and row["error"] is None
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["result"] == "done"


def test_c204_a_finished_run_removes_what_an_interrupted_run_left_aside(tmp_path, monkeypatch):
    (tmp_path / "prev-result.json").write_text("from an interrupted run", encoding="utf-8")
    (tmp_path / "prev-stderr.txt").write_text("from an interrupted run", encoding="utf-8")
    done = tw.subprocess.CompletedProcess([], 0, result_event(num_turns=1), "")
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: done)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    print("PROOF_REACHED", flush=True)
    assert row["ok"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]


def test_c204_a_worker_not_started_keeps_its_earlier_answer(tmp_path, monkeypatch):
    old_files(tmp_path)

    def no_start(cmd, **kwargs):   # the real spawn failure: nothing runnable at that path
        return tw.bare.run_tree([str(tmp_path / "no-such-program.exe")], **kwargs)

    monkeypatch.setattr(tw, "run_tree", no_start)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: dict(os.environ))
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    assert "could not start the worker" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


# C205

WAITS = [sys.executable, "-c", "import sys; sys.stdin.read()"]   # a free stand-in for the worker


def test_c205_an_error_after_the_worker_started_does_not_claim_zero_cost(tmp_path, monkeypatch):
    def pipe_broke(self, input=None, timeout=None):   # the real bare.run_tree re-raises what communicate() raised
        raise OSError(errno.EPIPE, "Broken pipe")

    old_files(tmp_path)
    monkeypatch.setattr(tw.subprocess.Popen, "communicate", pipe_broke)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: dict(os.environ))
    row = tw.run_one(WAITS, tmp_path, "task", 20)
    monkeypatch.undo()
    print("PROOF_REACHED", flush=True)
    assert row["ok"] is False
    assert row["cost_known"] is False and row["cost_usd"] is None
    assert "could not start" not in row["error"] and "Broken pipe" in row["error"]
    assert "result.json" not in os.listdir(tmp_path)   # the earlier answer does not read as this run's


def test_c205_no_free_handle_for_the_pipes_is_a_worker_not_started(tmp_path, monkeypatch):
    def no_handles(self, stdin, stdout, stderr):   # Popen fails before any process exists, as with high --jobs
        raise OSError(errno.EMFILE, "Too many open files")

    old_files(tmp_path)
    monkeypatch.setattr(tw.subprocess.Popen, "_get_handles", no_handles)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: dict(os.environ))
    row = tw.run_one(WAITS, tmp_path, "task", 20)
    monkeypatch.undo()
    print("PROOF_REACHED", flush=True)
    assert "could not start the worker" in row["error"] and "Too many open files" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_c205_a_folder_that_cannot_be_looked_at_is_not_sent(tmp_path, monkeypatch):
    def unreadable(folder):
        raise PermissionError(errno.EACCES, "Permission denied")

    old_files(tmp_path)
    started = []
    monkeypatch.setattr(tw, "folder_marks", unreadable)
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: started.append(cmd))
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    monkeypatch.undo()
    print("PROOF_REACHED", flush=True)
    assert started == []
    assert row["error"].startswith("not sent:") and "Permission denied" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


# C206

def run_main(monkeypatch, tmp_path, argv, run_all=lambda *a, **k: 0, disk_full=False):
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    prompt = tmp_path / "task.md"
    prompt.write_text("do it", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    monkeypatch.setattr(tw.shutil, "which", lambda name: str(tmp_path / "claude.exe"))
    monkeypatch.setattr(tw, "run_all", run_all)
    monkeypatch.setattr(sys, "argv", ["run_tool_worker.py", "--prompt-file", str(prompt), "--model", "sonnet",
                                      "--tools", "Read", "--budget-usd", "1", "--jobs", "1", *argv])
    if disk_full:
        full_disk(monkeypatch)
    return tw.main()


def test_c206_skill_at_a_drive_root_is_refused(tmp_path, monkeypatch, capsys):
    skill, work = tmp_path / "skill", tmp_path / "w"
    skill.mkdir(), work.mkdir()
    (skill / "SKILL.md").write_text("---\nname: s\n---\n", encoding="utf-8")
    # Stands for --skill D:\ on another drive; elsewhere the only path without a name is the root itself.
    root = Path(("Q:/" if tmp_path.drive.upper() != "Q:" else "R:/") if os.name == "nt" else "/")
    real = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: root if self == skill else real(self, strict))
    reached = []
    with pytest.raises(SystemExit) as stop:
        run_main(monkeypatch, tmp_path, ["--skill", str(skill), "--dirs", str(work)],
                 run_all=lambda a, cmd, folders, keep, template: reached.append(keep) or 0)
    print("PROOF_REACHED", flush=True)
    assert stop.value.code == 2 and reached == []
    assert "drive or share root" in capsys.readouterr().err


# C207

def test_c207_settings_file_is_removed_when_the_launch_stops_before_the_wave(tmp_path, monkeypatch):
    (tmp_path / "w").mkdir()
    written = []
    real = tw.write_worker_settings

    def noting(hooks, excludes):
        written.append(real([{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}], excludes))
        return written[-1]

    def stopped(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(tw, "write_worker_settings", noting)
    monkeypatch.setattr(tw, "worker_cmd", stopped)
    try:
        with pytest.raises(KeyboardInterrupt):
            run_main(monkeypatch, tmp_path, ["--dirs", str(tmp_path / "w")])
        print("PROOF_REACHED", flush=True)
        assert written and written[0] is not None and not written[0].exists()
    finally:
        for path in written:
            path.unlink(missing_ok=True)


def test_c207_settings_that_cannot_be_written_start_no_worker(tmp_path, monkeypatch, capsys):
    (tmp_path / "w").mkdir()
    (tmp_path / "config").mkdir()
    hooks = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]}}
    (tmp_path / "config" / "settings.json").write_text(json.dumps(hooks), encoding="utf-8")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tw.tempfile, "tempdir", str(temp))
    reached = []
    code = run_main(monkeypatch, tmp_path, ["--dirs", str(tmp_path / "w")], run_all=lambda *a: reached.append(a) or 0,
                    disk_full=True)
    monkeypatch.undo()
    print("PROOF_REACHED", flush=True)
    assert code == 5 and reached == []
    err = capsys.readouterr().err
    assert "no worker started" in err and "apply to every worker" not in err
    assert os.listdir(temp) == []   # the half-written settings file is not left behind


# C208

def test_c208_a_plain_file_where_the_skill_goes_is_cleared(tmp_path):
    dest = tmp_path / ".claude" / "skills" / "s"
    dest.parent.mkdir(parents=True)
    dest.write_text("half a copy", encoding="utf-8")
    assert tw.fresh_skill_folder(tmp_path, "s") == dest
    print("PROOF_REACHED", flush=True)
    assert not os.path.lexists(dest)


# C209

def test_c209_an_old_copy_with_a_read_only_file_is_cleared(tmp_path):
    dest = tmp_path / ".claude" / "skills" / "s"
    locked = dest / ".git" / "objects" / "ab"
    locked.parent.mkdir(parents=True)
    locked.write_text("blob", encoding="utf-8")
    os.chmod(locked, stat.S_IREAD)
    try:
        assert tw.fresh_skill_folder(tmp_path, "s") == dest
        print("PROOF_REACHED", flush=True)
        assert not dest.exists()
    finally:
        if locked.exists():
            os.chmod(locked, stat.S_IWRITE)


def test_c209_a_failure_the_handler_cannot_mend_stays_an_oserror(tmp_path, monkeypatch):
    """Model of shutil.rmtree's error call (shutil.py, _rmtree_safe_fd): func may be os.open, which takes more than a path."""
    dest = tmp_path / ".claude" / "skills" / "s"
    dest.mkdir(parents=True)

    def rmtree(path, onerror=None, onexc=None):
        try:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        except OSError as exc:
            onexc(os.open, str(path), exc) if onexc else onerror(os.open, str(path), sys.exc_info())

    monkeypatch.setattr(tw.shutil, "rmtree", rmtree)
    print("PROOF_REACHED", flush=True)
    with pytest.raises(PermissionError):   # what main() catches; a TypeError would be a traceback
        tw.fresh_skill_folder(tmp_path, "s")
