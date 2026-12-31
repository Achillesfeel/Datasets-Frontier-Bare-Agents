"""Tests for run_tool_worker.py. Offline."""
import argparse
import contextlib
import errno
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

import run_tool_worker as tw
import run_tool_worker as w

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


def test_trees_are_hashed_side_by_side_in_blocks(tmp_path, monkeypatch):
    size, block = 3 << 20, 1 << 20
    folders = [tmp_path / f"w{i}" for i in range(4)]
    for i, folder in enumerate(folders):   # w0 and w1 are equal, and so are w2 and w3
        skill = folder / ".claude" / "skills" / "kept"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("skill", encoding="utf-8")
        (skill / "asset.bin").write_bytes(bytes([i // 2]) * size)

    real = hashlib.sha256
    together = threading.Barrier(4)
    interrupting, started, released = threading.Event(), threading.Event(), threading.Event()
    sizes, overlaps, listed = [], [], []

    class Spy:
        def __init__(self, data=b""):
            self.real = real()
            if data:
                self.update(data)

        def update(self, data):
            sizes.append(len(data))
            if interrupting.is_set():
                started.set()
                released.wait(10)
            elif len(data) >= block:
                try:
                    together.wait(timeout=5)   # passes only with all four folders being hashed at once
                    overlaps.append(1)
                except threading.BrokenBarrierError:
                    pass
            self.real.update(data)

        def hexdigest(self):
            return self.real.hexdigest()

    monkeypatch.setattr(tw.hashlib, "sha256", Spy)
    monkeypatch.setattr(tw, "listed_skills", lambda cmd, folder: listed.append(folder.name) or ["kept", folder.name])
    assert tw.discover_hidden([], folders, ["kept"], 4) == [["w0"], ["w0"], ["w2"], ["w2"]]
    assert sorted(listed) == ["w0", "w2"]
    assert overlaps, "the folders were hashed one after another"
    assert max(sizes) <= block, "a file was hashed whole"

    def interrupted_wait(*args, **kwargs):
        assert started.wait(10)
        raise KeyboardInterrupt

    sizes.clear()
    interrupting.set()
    monkeypatch.setattr(tw.concurrent.futures, "wait", interrupted_wait)
    monkeypatch.setattr(tw, "kill_all_trees", released.set)   # called once the threads were told to stop
    before = set(threading.enumerate())
    with pytest.raises(KeyboardInterrupt):
        tw.discover_hidden([], folders, ["kept"], 4)
    # A hashing thread the interrupt left running is waited for, so the blocks it goes on to hash are counted.
    for thread in set(threading.enumerate()) - before:
        thread.join(30)
    assert sum(sizes) <= 4 * (block + 5), "hashing went on after the interrupt"


def _stream(text):
    events = [
        {"type": "assistant", "message": {"model": "m", "stop_reason": "tool_use",
                                          "content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {}}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                                  "content": text}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "done", "num_turns": 2,
         "stop_reason": "end_turn", "session_id": "s1"},
    ]
    return chr(10).join(json.dumps(e) for e in events)


def test_os_permission_denied_is_not_a_refusal():
    ran_and_failed = ("cat: /etc/shadow: Permission denied",
                      "git@host: Permission denied (publickey).",
                      "error: request denied by the user table; role not allowed to use it")
    for text in ran_and_failed:
        outer, info = tw.worker_result(_stream(text))
        assert "refused" not in info and "refusal_error" not in info, text
        assert not outer.get("permission_denials"), text
        assert info["tool_calls"] == 1 and not info["last_tool_refused"]
    real_refusals = ("Claude requested permissions to use Bash, but you haven't granted it yet.",
                     "Permission to use Bash has been denied.",
                     "PreToolUse:Bash hook error: blocked by the guard")
    for text in real_refusals:
        outer, info = tw.worker_result(_stream(text))
        assert info["refused"] == 1 and "every tool call was refused" in info["refusal_error"], text
        assert outer["permission_denials"] == [{"tool_use_id": "t1", "tool_name": "Bash"}]


DONE = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                   "num_turns": 1, "stop_reason": "end_turn"})


NAMES = ("result.json", "stderr.txt")


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize("kind", ["hard", "symlink", "folder", "own", "surrogate"])
def test_result_files_are_new_files(tmp_path, monkeypatch, kind, late):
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


@pytest.mark.parametrize("kind", ["missing_parent", "directory", "read_only", "usable"])
def test_out_is_opened_once_before_any_copy_or_spend(tmp_path, monkeypatch, capsys, kind):
    work, skill, prompt = tmp_path / "work", tmp_path / "skill", tmp_path / "task.md"
    work.mkdir()
    skill.mkdir()
    (skill / "SKILL.md").write_text("A skill", encoding="utf-8")
    prompt.write_text("Do the task", encoding="utf-8")
    out = tmp_path / "logs" / "live.jsonl" if kind == "missing_parent" else tmp_path / "live.jsonl"
    if kind == "directory":
        out.mkdir()
    if kind == "read_only":
        out.write_text("", encoding="utf-8")
        out.chmod(0o444)
        if os.access(out, os.W_OK):
            pytest.skip("this user can write read-only files")
    events, real_open = [], Path.open

    def spy_open(self, *args, **kwargs):
        if self == out:
            events.append("open")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", spy_open)
    monkeypatch.setattr(tw, "discover_hidden", lambda *args: events.append("discover") or [[]])
    monkeypatch.setattr(tw, "probe", lambda *args: events.append("probe") or {"input_tokens": 1, "cost_usd": 0.01})
    monkeypatch.setattr(tw, "run_one", lambda cmd, folder, *args: {"folder": str(folder), "ok": True, "cost_usd": 0})
    monkeypatch.setattr(tw, "guard_hooks", lambda: [])
    monkeypatch.setattr(tw.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "haiku", "--skill", str(skill),
        "--tools", "Read", "--budget-usd", "1", "--jobs", "1", "--pulse-seconds", "0", "--out", str(out)])
    try:
        code = tw.main()
    except OSError as exc:
        code = exc
    if kind == "usable":
        assert code == 0 and events == ["open", "discover", "probe"]
        assert tw.main() == 0   # a second launch appends to the existing file
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        assert [row["folder"] for row in rows] == [str(work.resolve())] * 2
    else:
        assert events == ["open"], "discovery or the paid probe ran before --out was checked"
        assert code == 4 and "--out" in capsys.readouterr().err
        assert not (work / ".claude").exists()


def test_result_write_failure_does_not_stop_the_wave(tmp_path, monkeypatch):
    folders = [tmp_path / name for name in ("emoji", "removed", "healthy")]
    for folder in folders:
        folder.mkdir()
    reports = {"emoji": "cut \ud83d", "removed": "paid report", "healthy": "all good"}
    started = []

    def fake_run_tree(cmd, **kwargs):
        folder = kwargs["cwd"]
        started.append(folder.name)
        if folder.name == "removed":
            folder.rmdir()
        event = {"type": "result", "subtype": "success", "is_error": False, "stop_reason": "end_turn",
                 "num_turns": 1, "result": reports[folder.name]}
        return SimpleNamespace(stdout=json.dumps(event), stderr="", returncode=0)

    monkeypatch.setattr(tw, "probe", lambda *args, **kwargs: {"input_tokens": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw, "run_tree", fake_run_tree)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: None)
    out = tmp_path / "live.jsonl"
    a = SimpleNamespace(skill=[], timeout=5, max_overhead_tokens=100, out=out, pulse_seconds=0,
                        key_file=None, per_key=None, jobs=1, control=None)

    try:
        code = tw.run_all(a, ["claude"], folders, [], "task")
    except (OSError, UnicodeError) as exc:
        code = exc

    assert code == 10, f"one folder's write failure ended the wave: {code!r}"
    assert started == ["emoji", "removed", "healthy"]
    rows = {Path(r["folder"]).name: r for r in map(json.loads, out.read_text(encoding="utf-8").splitlines())}
    assert rows["emoji"]["ok"] and rows["healthy"]["ok"]
    assert json.loads((folders[0] / "result.json").read_text(encoding="utf-8"))["result"] == "cut ?"
    assert not rows["removed"]["ok"] and rows["removed"]["report"] == "paid report"
    assert "could not write its result files" in rows["removed"]["error"]


def test_bom_settings_are_read(tmp_path):
    folder = tmp_path / "work"
    path = folder / ".claude" / "settings.json"
    path.parent.mkdir(parents=True)
    before = {"skillOverrides": {"kept": "off", "other": "off"}, "model": "x"}
    # utf-8-sig writes the BOM that PowerShell 5.1 and Notepad put at the start of the file
    path.write_text(json.dumps(before), encoding="utf-8-sig")
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    tw.unhide_skills(folder, ["kept"])
    assert json.loads(path.read_text(encoding="utf-8-sig")) == {"skillOverrides": {"other": "off"}, "model": "x"}

    path.write_text(json.dumps(before), encoding="utf-8-sig")
    tw.hide_skills(folder, ["third"])
    assert json.loads(path.read_text(encoding="utf-8-sig")) == {
        "skillOverrides": {"kept": "off", "other": "off", "third": "off"}, "model": "x"}


BOM = b"\xef\xbb\xbf"


def test_hide_skills_reads_bom_and_names_a_non_object_file(tmp_path):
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


def test_deeply_nested_control_file_warns_and_keeps_values(tmp_path, monkeypatch):
    control = tmp_path / "control.json"
    control.write_text("[" * 100000, encoding="utf-8")
    warnings = []
    monkeypatch.setattr(tw, "warn_once", warnings.append)
    live = {"jobs": 3, "per_key": None, "stagger": 0, "pause": False}
    before = dict(live)
    try:
        tw.read_control(control, live, False)
    except RecursionError as exc:
        raise AssertionError(f"read_control let RecursionError escape: {exc}")
    assert live == before
    assert len(warnings) == 1
    assert "not readable as JSON" in warnings[0] and "keeping the last good values" in warnings[0]


def test_removed_folder_gives_a_failed_row(tmp_path, monkeypatch):
    gone = tmp_path / "07"   # never created: stands for a folder removed while it waited
    calls = []

    def no_start(cmd, **kwargs):
        calls.append(kwargs.get("cwd"))
        raise FileNotFoundError(2, "No such file or directory", str(kwargs.get("cwd")))

    monkeypatch.setattr(tw, "run_tree", no_start)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})

    row = tw.run_one(["claude", "-p"], gone, "do the task in {DIR}", 5)

    assert calls == [gone]
    assert row["folder"] == str(gone)
    assert row["ok"] is False
    assert "could not start the worker" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert not gone.exists()   # nothing was written for a worker that never ran


def test_skill_names_differing_only_by_case_are_refused(tmp_path, monkeypatch, capsys):
    for parent, name in (("a", "Review"), ("b", "review")):
        skill = tmp_path / parent / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: review\n---\n", encoding="utf-8")
    # As on macOS, where os.path.normcase returns its argument unchanged.
    monkeypatch.setattr(tw.os.path, "normcase", lambda s: s)
    monkeypatch.setattr(tw.sys, "platform", "darwin")
    # The working folder does not exist, so the current code gets past the name check and returns 5
    # before anything is copied or started.
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(tmp_path / "task.md"), "--dirs", str(tmp_path / "work"),
        "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1",
        "--skill", str(tmp_path / "a" / "Review"), "--skill", str(tmp_path / "b" / "review")])
    with pytest.raises(SystemExit) as stopped:
        tw.main()
    assert stopped.value.code == 2
    assert "different --skill folders cannot share a name" in capsys.readouterr().err


def test_same_folder_two_spellings_refused(tmp_path, monkeypatch, capsys):
    # Stand-in for a case-insensitive POSIX volume: resolve() leaves two spellings of one folder different.
    # Here the second spelling goes through "x/..", which works on every file system.
    (tmp_path / "A").mkdir()
    (tmp_path / "x").mkdir()
    prompt = tmp_path / "task.md"
    prompt.write_text("do the task in {DIR}", encoding="utf-8")
    first = tmp_path / "A"
    second = tmp_path / "x" / ".." / "A"
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: self.absolute())
    assert first.resolve() != second.resolve() and first.stat().st_ino == second.stat().st_ino
    # No worker can start: main stops at the missing CLI (exit 5) if the folder check lets the pair through.
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(first), str(second),
        "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1"])
    with pytest.raises(SystemExit) as exc:
        tw.main()
    assert exc.value.code == 2
    assert "give each worker a different folder" in capsys.readouterr().err


def test_skill_copy_is_fresh_and_stays_inside(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    src = base / "src" / "review"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("new", encoding="utf-8")
    outside = base / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("theirs", encoding="utf-8")

    stale = base / "w1"
    old = stale / ".claude" / "skills" / "review"
    old.mkdir(parents=True)
    (old / "extra.py").write_text("left by an earlier worker", encoding="utf-8")
    folders = [stale]

    linked = base / "w2"
    dest = linked / ".claude" / "skills" / "review"
    dest.parent.mkdir(parents=True)
    try:   # Windows may not allow symlinks; the stale-folder half still shows the fault
        os.symlink(outside, dest, target_is_directory=True)
        folders.append(linked)
    except (OSError, NotImplementedError):
        pass

    monkeypatch.setattr(tw, "probe", lambda *args, **kwargs: {"error": "stopped by the test"})
    a = types.SimpleNamespace(skill=[src], timeout=10, jobs=1)
    assert tw.run_wave(a, ["claude"], folders, [], "task", None) == 12

    assert sorted(p.name for p in old.iterdir()) == ["SKILL.md"]
    assert (old / "SKILL.md").read_text(encoding="utf-8") == "new"
    assert (outside / "SKILL.md").read_text(encoding="utf-8") == "theirs"
    if linked in folders:
        assert not dest.is_symlink()
        assert (dest / "SKILL.md").read_text(encoding="utf-8") == "new"


def test_probe_runs_under_signal_guard(tmp_path, monkeypatch):
    guard = {"depth": 0}
    seen = []
    killed = []

    @contextlib.contextmanager
    def fake_exit_on_signals():
        guard["depth"] += 1
        try:
            yield
        finally:
            guard["depth"] -= 1

    def fake_probe(cmd, folder, timeout):
        seen.append(guard["depth"] > 0)
        raise SystemExit(143)   # what a hang-up or a plain kill becomes under exit_on_signals

    monkeypatch.setattr(tw.bare, "exit_on_signals", fake_exit_on_signals)
    monkeypatch.setattr(tw, "probe", fake_probe)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: killed.append(1))
    a = argparse.Namespace(skill=[], timeout=10)

    with pytest.raises(SystemExit):
        tw.run_wave(a, ["claude"], [tmp_path], [], "task", None)

    assert seen == [True], "the probe ran outside bare.exit_on_signals(), so a hang-up would orphan it"
    assert killed == [1], "the probe's tree was not stopped on the way out"


class BrokenStderr:
    """A stderr whose reader has gone by the time the worker's progress line is printed."""

    def write(self, s):
        if "w1: done" in s:
            raise BrokenPipeError(32, "Broken pipe")
        return len(s)

    def flush(self):
        pass


def test_row_written_when_stderr_broken(tmp_path, monkeypatch):
    folder = tmp_path / "w1"
    folder.mkdir()
    target = tmp_path / "live.jsonl"

    def fake_run_one(cmd, work, template, timeout):
        return {"folder": str(work), "ok": True, "turns": 1, "report": "x", "error": None, "cost_usd": 0.5}

    monkeypatch.setattr(tw, "probe", lambda cmd, work, timeout: {"cost_usd": 0.0, "input_tokens": 1})
    monkeypatch.setattr(tw, "run_one", fake_run_one)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: None)
    monkeypatch.setattr(tw.bare, "exit_on_signals", contextlib.nullcontext)
    a = argparse.Namespace(skill=[], skills="off", jobs=1, timeout=10, max_overhead_tokens=12000,
                           pulse_seconds=0, key_file=None, per_key=None, control=None)
    out = target.open("a", encoding="utf-8")
    try:
        with monkeypatch.context() as m:
            m.setattr(sys, "stderr", BrokenStderr())
            with pytest.raises(OSError):   # a closed stderr still stops the run, as before
                tw.run_wave(a, ["claude"], [folder], [], "task", out)
    finally:
        out.close()
    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1, "the finished worker's row must reach --out even when stderr is broken"
    assert json.loads(lines[0])["folder"] == str(folder)


def test_probe_runs_inside_exit_on_signals(tmp_path, monkeypatch):
    active, seen, killed = [], [], []

    @contextlib.contextmanager
    def fake_exit_on_signals():
        active.append(1)
        try:
            yield
        finally:
            active.pop()

    def fake_probe(cmd, folder, timeout):
        seen.append(bool(active))
        return {"error": "stopped for the test"}

    monkeypatch.setattr(tw.bare, "exit_on_signals", fake_exit_on_signals)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: killed.append(1))
    monkeypatch.setattr(tw, "probe", fake_probe)
    a = types.SimpleNamespace(skill=[], timeout=5, max_overhead_tokens=12000)

    assert tw.run_wave(a, ["claude"], [tmp_path], [], "task", None) == 12
    # The fault: the probe ran with SIGHUP and SIGTERM still at their default action.
    assert seen == [True]
    assert killed == []

    def exiting_probe(cmd, folder, timeout):
        raise SystemExit(1)   # what a caught signal becomes

    monkeypatch.setattr(tw, "probe", exiting_probe)
    with pytest.raises(SystemExit):
        tw.run_wave(a, ["claude"], [tmp_path], [], "task", None)
    assert killed == [1]
    assert active == []


def test_guard_hooks_survive_a_bom_and_bad_settings_warn(tmp_path, monkeypatch):
    warnings = []
    monkeypatch.setattr(tw, "warn_once", lambda message, *args, **kwargs: warnings.append(message))
    groups = [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]
    path = tmp_path / "settings.json"

    # A missing file means no guards, and is not worth a warning.
    assert tw.guard_hooks(path) == []
    assert warnings == []

    # A UTF-8 BOM, as Windows PowerShell 5.1 writes it, must not drop the guards.
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"hooks": {"PreToolUse": groups}}).encode("utf-8"))
    assert tw.guard_hooks(path) == groups
    assert warnings == []

    # A file that exists but does not parse still gives [], but no longer silently.
    path.write_text('{"hooks": {},}', encoding="utf-8")
    assert tw.guard_hooks(path) == []
    assert len(warnings) == 1 and str(path) in warnings[0]


def test_kept_skill_is_cleared_after_an_earlier_run_hid_it(tmp_path, monkeypatch):
    def settings(folder):
        return json.loads((folder / ".claude" / "settings.json").read_text(encoding="utf-8"))

    lists_off = {}

    def fake_listed(cmd, folder, timeout=120):
        overrides = settings(folder).get("skillOverrides") or {}
        return [s for s in ("a", "b") if lists_off["value"] or overrides.get(s) != "off"]

    monkeypatch.setattr(tw, "listed_skills", fake_listed)
    # The probe error ends run_all right after the skills are set, before any worker starts.
    monkeypatch.setattr(tw, "probe", lambda *args, **kwargs: {"error": "stop here"})
    args = SimpleNamespace(skill=[], jobs=1, timeout=10)

    # Whether or not Claude Code lists switched-off skills, the second run must keep b and hide a.
    for value in (True, False):
        lists_off["value"] = value
        folder = tmp_path / f"work_{value}"
        for name in ("a", "b"):
            skill = folder / ".claude" / "skills" / name
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(name, encoding="utf-8")
        start = {"env": {"X": "1"}, "skillOverrides": {"other": "off"}}
        (folder / ".claude" / "settings.json").write_text(json.dumps(start), encoding="utf-8")

        assert tw.run_all(args, [], [folder], ["a"], "task") == 12
        assert settings(folder)["skillOverrides"] == {"other": "off", "b": "off"}

        code = tw.run_all(args, [], [folder], ["b"], "task")
        assert settings(folder)["skillOverrides"] == {"other": "off", "a": "off"}
        assert settings(folder)["env"] == {"X": "1"}
        assert code == 12


def test_huge_per_key_does_not_crash_read_control(tmp_path, capsys):
    huge = 10 ** 400
    control = tmp_path / "control.json"
    control.write_text('{"per_key": ' + str(huge) + ', "stagger": 0.5, "pause": true}', encoding="utf-8")
    live = {"jobs": 4, "per_key": 2, "stagger": 0, "pause": False}

    tw.read_control(control, live, True)

    assert live == {"jobs": 4, "per_key": huge, "stagger": 0.5, "pause": True}
    err = capsys.readouterr().err
    assert f"control: per_key 2 -> {huge}" in err
    assert "control: stagger 0 -> 0.5" in err
    assert "control: pause false -> true" in err

    # The next change shows the huge value as the old one.
    control.write_text('{"per_key": 3}', encoding="utf-8")
    tw.read_control(control, live, True)
    assert live["per_key"] == 3
    assert f"control: per_key {huge} -> 3" in capsys.readouterr().err


def test_timeout_always_yields_a_row(tmp_path, monkeypatch):
    folders = [tmp_path / "surrogate", tmp_path / "removed"]
    for folder in folders:
        folder.mkdir()
    out = tmp_path / "live.jsonl"

    def fake_run_tree(cmd, **kwargs):
        folder = kwargs["cwd"]
        text = "half " + chr(0xD83D) if folder.name == "surrogate" else "plain"
        if folder.name == "removed":
            shutil.rmtree(folder)
        event = {"type": "assistant", "session_id": "s1",
                 "message": {"model": "m", "content": [{"type": "text", "text": text}]}}
        raise subprocess.TimeoutExpired(cmd, kwargs["timeout"], output=json.dumps(event), stderr="some stderr")

    monkeypatch.setattr(tw, "run_tree", fake_run_tree)
    monkeypatch.setattr(tw, "probe", lambda *args: {"input_tokens": 1, "cost_usd": 0.0})
    a = argparse.Namespace(skill=[], timeout=5, max_overhead_tokens=100, out=out, pulse_seconds=0,
                           key_file=None, jobs=1, per_key=None, control=None)

    assert tw.run_all(a, ["claude"], folders, [], "task") == 10

    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [r["stop"] for r in rows] == ["timed_out", "timed_out"]
    assert [r["partial_text"] for r in rows] == ["half ?", "plain"]
    assert rows[0]["error"] == "timed out after 5s"
    assert rows[1]["error"].startswith("timed out after 5s")
    saved = json.loads((folders[0] / "result.json").read_text(encoding="utf-8"))
    assert saved["timed_out"] is True and saved["partial_text"] == "half ?"
    assert (folders[0] / "stderr.txt").read_text(encoding="utf-8") == "some stderr"


def test_different_skills_with_one_name_are_rejected(tmp_path, monkeypatch, capsys):
    skills = []
    for team in ("teamA", "teamB"):
        skill = tmp_path / team / "review"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(team, encoding="utf-8")
        skills.append(skill)
    work = tmp_path / "work"
    work.mkdir()
    prompt = tmp_path / "task.md"
    prompt.write_text("Do the task", encoding="utf-8")
    launched = []

    def fake_run_all(a, cmd, folders, keep, template):
        launched.append(keep)
        return 0

    monkeypatch.setattr(tw, "run_all", fake_run_all)
    monkeypatch.setattr(tw, "guard_hooks", lambda: [])
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: "claude")

    def launch(first, second):
        monkeypatch.setattr(sys, "argv", [
            "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "haiku",
            "--tools", "Read", "--budget-usd", "1", "--jobs", "1",
            "--skill", str(first), "--skill", str(second)])
        return tw.main()

    # The same folder given twice is harmless and still accepted.
    assert launch(skills[0], skills[0]) == 0
    assert launched == [["review"]]

    with pytest.raises(SystemExit) as stopped:
        launch(skills[0], skills[1])
    assert stopped.value.code == 2
    assert "share a name" in capsys.readouterr().err
    assert launched == [["review"]]


def test_skill_copy_error_starts_no_worker(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source" / "review"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("review", encoding="utf-8")
    folder = tmp_path / "work"
    (folder / ".claude").mkdir(parents=True)
    # A plain file where the skills folder belongs makes the real copy fail on every platform.
    (folder / ".claude" / "skills").write_text("in the way", encoding="utf-8")
    started = []

    def discover(*args):
        started.append("discovery")
        return [[]]

    def probe(*args):
        started.append("probe")
        return {"error": "the probe must not run"}

    monkeypatch.setattr(tw, "discover_hidden", discover)
    monkeypatch.setattr(tw, "probe", probe)
    args = SimpleNamespace(skill=[source], jobs=1, timeout=10)

    assert tw.run_all(args, ["claude"], [folder], ["review"], "task") == 5
    assert "no worker started" in capsys.readouterr().err
    assert started == []


def test_load_check_names_the_only_folder_it_measured(tmp_path, monkeypatch, capsys):
    folders = [tmp_path / name for name in ("first", "second", "third")]
    for folder in folders:
        folder.mkdir()
    (folders[1] / "CLAUDE.md").write_text("large instructions " * 1000, encoding="utf-8")
    probed = []

    def fake_probe(cmd, folder, timeout):
        probed.append(folder)
        return {"input_tokens": 100, "cost_usd": 0.0}

    def fake_run_one(cmd, folder, template, timeout):
        return {"folder": str(folder), "ok": True, "turns": 1, "report": "done", "error": None, "cost_usd": 0.0}

    monkeypatch.setattr(tw, "probe", fake_probe)
    monkeypatch.setattr(tw, "run_one", fake_run_one)
    a = argparse.Namespace(skill=[], skills="on", jobs=1, timeout=10, max_overhead_tokens=15000, out=None,
                           pulse_seconds=0, key_file=None, per_key=None, control=None)

    assert tw.run_all(a, ["claude"], folders, [], "task") == 0

    lines = [line for line in capsys.readouterr().err.splitlines() if "load check passed" in line]
    assert len(lines) == 1
    assert probed == [folders[0]]
    assert f"measured only in {folders[0]}" in lines[0]
    assert "the other 2 folder(s) were not checked" in lines[0]


def test_failed_row_write_raises_instead_of_hanging(tmp_path, monkeypatch):
    error = OSError(28, "No space left on device")

    class FullDisk:
        closed = False

        def open(self, *args, **kwargs):
            return self

        def write(self, text):
            raise error

        def flush(self):
            pass

        def close(self):
            self.closed = True

    def fake_run_one(cmd, folder, template, timeout):
        return {"folder": str(folder), "ok": True, "turns": 1, "error": None, "cost_usd": 0.0}

    monkeypatch.setattr(tw, "probe", lambda *args: {"input_tokens": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw, "run_one", fake_run_one)
    monkeypatch.setattr(tw, "kill_all_trees", lambda: None)
    # run_all runs in a side thread here, where signal handlers cannot be set.
    monkeypatch.setattr(tw.bare, "exit_on_signals", contextlib.nullcontext)
    folder = tmp_path / "one"
    folder.mkdir()
    a = argparse.Namespace(skill=[], jobs=1, timeout=5, max_overhead_tokens=100, out=FullDisk(), key_file=None,
                           per_key=None, pulse_seconds=0, control=None)
    outcome = []

    def launch():
        try:
            outcome.append(tw.run_all(a, ["claude"], [folder], [], "task"))
        except OSError as exc:
            outcome.append(exc)

    launcher = threading.Thread(target=launch, daemon=True)
    launcher.start()
    launcher.join(10)
    assert not launcher.is_alive(), "the launcher hangs after a row could not be written"
    assert outcome == [error]


def test_no_stagger_uses_the_long_wait(tmp_path, monkeypatch):
    waits = []
    release = threading.Event()   # made before the patch, so its own waits are not recorded
    real = threading.Condition

    class Recording(real):
        def wait(self, timeout=None):
            if timeout is not None and threading.current_thread() is threading.main_thread():
                waits.append(timeout)
                if len(waits) >= 3:
                    release.set()
            return super().wait(timeout)

    def fake_run_one(cmd, folder, template, timeout):
        assert release.wait(20), "the scheduler never waited three times"
        return {"folder": str(folder), "ok": True, "turns": 1, "cost_usd": 0.0}

    monkeypatch.setattr(tw, "probe", lambda *args: {"input_tokens": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw, "run_one", fake_run_one)
    monkeypatch.setattr(tw.threading, "Condition", Recording)
    folder = tmp_path / "one"
    folder.mkdir()
    a = SimpleNamespace(skill=[], jobs=1, timeout=30, max_overhead_tokens=100, out=None, pulse_seconds=0,
                        key_file=None, per_key=None, control=None)

    assert tw.run_all(a, ["claude"], [folder], [], "task") == 0
    assert len(waits) >= 3
    assert min(waits) >= 0.1, f"the scheduler polled with short waits: {waits[:5]}"


def _worker(tmp_path, name):
    folder = tmp_path / name
    skill = folder / ".claude" / "skills" / "s"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: s\n---\nDo it.\n", encoding="utf-8")
    return folder


def test_ds_store_keeps_folders_grouped(tmp_path, monkeypatch):
    a, b, c = (_worker(tmp_path, n) for n in ("a", "b", "c"))
    # What Finder leaves behind when a folder is opened on macOS.
    (b / ".claude" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1")
    (b / ".claude" / "skills" / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1 other")

    assert tw.skill_set_key(a, ["s"]) == tw.skill_set_key(b, ["s"])

    calls = []

    def fake_listed(cmd, folder, timeout=120):
        calls.append(folder)
        return ["s", "other"]

    monkeypatch.setattr(tw, "listed_skills", fake_listed)
    hidden = tw.discover_hidden(["claude"], [a, b, c], ["s"], 4)
    assert hidden == [["other"], ["other"], ["other"]]
    assert len(calls) == 1   # one claude start for the three identical folders

    # A real difference still gives a folder its own key.
    (c / ".claude" / "skills" / "s" / "notes.md").write_text("extra", encoding="utf-8")
    assert tw.skill_set_key(a, ["s"]) != tw.skill_set_key(c, ["s"])


def _folder(tmp_path, name) -> Path:
    folder = tmp_path / name
    (folder / ".claude").mkdir(parents=True)
    # Not a settings file on a case-sensitive file system, and it holds a key besides skillOverrides.
    (folder / ".claude" / "Settings.json").write_text('{"model": "x"}', encoding="utf-8")
    return folder


def test_settings_name_in_another_case_is_grouped_on_case_sensitive_fs(tmp_path, monkeypatch):
    a, b = _folder(tmp_path, "a"), _folder(tmp_path, "b")

    def case_sensitive(first, second):   # as on Linux: .claude/settings.json does not exist beside Settings.json
        raise FileNotFoundError(str(second))

    monkeypatch.setattr(tw.os.path, "samefile", case_sensitive)
    key_a, key_b = tw.skill_set_key(a, []), tw.skill_set_key(b, [])
    assert key_a != a, "Settings.json was parsed as the settings file, so the folder is never grouped"
    assert key_a == key_b and key_a[0] == tmp_path

    # Where the file system ignores case (Windows, macOS) it is the settings file, so the folder stays on its own.
    monkeypatch.setattr(tw.os.path, "samefile", lambda first, second: True)
    assert tw.skill_set_key(a, []) == a


def test_warns_when_no_folder_has_the_key_file(tmp_path, monkeypatch, capsys):
    folders = [tmp_path / "a", tmp_path / "b"]
    for folder in folders:
        folder.mkdir()
        (folder / "key.txt").write_text("acct\n", encoding="utf-8")

    real_open = Path.open

    def exact_open(self, *args, **kwargs):
        # Linux and macOS: a file opens only under its exact name, capitals included.
        if self.name not in os.listdir(self.parent):
            raise FileNotFoundError(str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", exact_open)
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw, "run_one", lambda cmd, folder, template, timeout: {
        "folder": str(folder), "ok": True, "error": None, "turns": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw.bare, "exit_on_signals", contextlib.nullcontext)

    def wave(key_file):
        a = argparse.Namespace(skill=[], skills="off", jobs=2, timeout=5, pulse_seconds=0, control=None,
                               key_file=key_file, per_key=1, max_overhead_tokens=12000)
        code = tw.run_wave(a, ["claude"], folders, [], "task", None)
        return code, capsys.readouterr().err

    code, err = wave("Key.txt")
    assert code == 0
    assert "Key.txt" in err and "own key" in err, "no warning that --key-file matched no folder"

    code, err = wave("key.txt")
    assert code == 0
    assert "own key" not in err


def test_result_line_with_unicode_line_separator_is_kept():
    report = "first part\u2028second part\u0085third part\u2029end"
    events = [
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {"type": "result", "subtype": "success", "is_error": False, "result": report, "num_turns": 1,
         "session_id": "s1", "total_cost_usd": 0.01},
    ]
    # As Node's JSON.stringify writes it: these characters stay raw inside the string.
    stdout = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
    assert "\u2028" in stdout
    outer, info = tw.worker_result(stdout)
    assert outer.get("subtype") == "success"
    assert not outer.get("is_error")
    assert outer.get("result") == report


def test_skill_md_wrong_case_is_named(tmp_path, monkeypatch, capsys):
    skill = tmp_path / "myskill"
    skill.mkdir()
    (skill / "skill.md").write_text("# a skill\n", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    prompt = tmp_path / "task.md"
    prompt.write_text("do it\n", encoding="utf-8")

    real_is_file = Path.is_file

    def strict_is_file(self, *args, **kwargs):
        # Simulate a case-sensitive (POSIX) file system: the name must match a directory entry exactly.
        try:
            if self.name not in os.listdir(self.parent):
                return False
        except OSError:
            return False
        return real_is_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", strict_is_file)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet",
        "--tools", "Bash,Read", "--budget-usd", "1", "--jobs", "1", "--skill", str(skill)])
    with pytest.raises(SystemExit) as stopped:
        tw.main()
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    assert "found skill.md" in err and "exactly SKILL.md" in err


def test_macos_skill_names_fold_case(tmp_path, monkeypatch, capsys):
    skills = []
    for parent, name in (("a", "Review"), ("b", "review")):
        folder = tmp_path / parent / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text("# skill\n", encoding="utf-8")
        skills += ["--skill", str(folder)]
    argv = ["run_tool_worker.py", "--prompt-file", str(tmp_path / "task.md"), "--dirs", str(tmp_path / "missing"),
            "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1"] + skills
    monkeypatch.setattr(sys, "argv", argv)
    # As on POSIX: normcase changes nothing (on Windows it would lowercase and hide the fault).
    monkeypatch.setattr(tw.os.path, "normcase", lambda s: s)

    # Linux keeps its behaviour: the two names are different folders there, so the run goes on
    # to the next check and stops at the working folder that does not exist (exit 5).
    monkeypatch.setattr(tw.sys, "platform", "linux")
    assert tw.main() == 5
    capsys.readouterr()

    # macOS: both would be copied into one .claude/skills folder, so the launch must be refused.
    monkeypatch.setattr(tw.sys, "platform", "darwin")
    with pytest.raises(SystemExit) as stop:
        tw.main()
    assert stop.value.code == 2
    assert "different --skill folders cannot share a name" in capsys.readouterr().err


class SpellingPath(type(Path())):
    """Behaves as a path does on macOS: resolve() keeps the typed spelling and comparison is exact."""

    def resolve(self, strict=False):
        return type(self)(os.path.abspath(str(self)))

    def __eq__(self, other):
        return isinstance(other, Path) and str(self) == str(other)

    def __hash__(self):
        return hash(str(self))


def test_same_folder_two_spellings(tmp_path, monkeypatch, capsys):
    (tmp_path / "Job1").mkdir()
    if not (tmp_path / "job1").is_dir():
        pytest.skip("needs a case-insensitive file system, as on a default macOS or Windows volume")
    prompt = tmp_path / "task.md"
    prompt.write_text("do the task in {DIR}", encoding="utf-8")
    monkeypatch.setattr(tw, "Path", SpellingPath)
    # If the check lets the two spellings through, main stops here with 5 instead of starting workers.
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt),
        "--dirs", str(tmp_path / "Job1"), str(tmp_path / "job1"),
        "--model", "sonnet", "--tools", "Bash", "--budget-usd", "1", "--jobs", "1"])
    with pytest.raises(SystemExit) as stopped:
        tw.main()
    assert stopped.value.code == 2
    assert "give each worker a different folder" in capsys.readouterr().err


def test_alias_only_claude_gets_a_path_hint(tmp_path, monkeypatch, capsys):
    # POSIX condition simulated: claude exists only as a shell alias, so nothing is found on PATH.
    prompt = tmp_path / "task.md"
    prompt.write_text("Do the task in {DIR}.", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(tw.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet",
        "--tools", "Bash", "--budget-usd", "1", "--jobs", "1"])
    code = tw.main()
    err = capsys.readouterr().err
    assert code == 5
    assert "the claude CLI is not on PATH" in err
    assert "alias" in err, "the message must say that a shell alias does not count"
    assert "~/.local/bin" in err and "~/.claude/local" in err, "the message must name the usual install folders"


def test_probe_runs_under_exit_on_signals(tmp_path, monkeypatch):
    state = {"inside": False, "seen": [], "killed": 0}

    @contextlib.contextmanager
    def guard():
        # Stands in for the POSIX SIGTERM/SIGHUP handlers: records whether they are installed.
        state["inside"] = True
        try:
            yield
        finally:
            state["inside"] = False

    def fake_probe(cmd, folder, timeout):
        state["seen"].append(state["inside"])
        raise SystemExit(143)   # what the handler raises when a plain kill arrives during the probe

    def fake_kill():
        state["killed"] += 1

    monkeypatch.setattr(tw.bare, "exit_on_signals", guard)
    monkeypatch.setattr(tw, "probe", fake_probe)
    monkeypatch.setattr(tw, "kill_all_trees", fake_kill)
    a = argparse.Namespace(skill=[], timeout=10, jobs=1)
    with pytest.raises(SystemExit):
        tw.run_wave(a, ["claude"], [tmp_path], [], "task", None)
    assert state["seen"] == [True], "the probe ran without the signal handlers installed"
    assert state["killed"] == 1, "the probe's process tree was not stopped on the way out"


def call_main(monkeypatch, tmp_path, *extra):
    """Run main() for one folder; with no claude to find, it can never start a worker."""
    prompt = tmp_path / "task.md"
    prompt.write_text("Do the task", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(w.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(sys, "argv", [
        "run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet",
        "--tools", "Read", "--budget-usd", "1", "--jobs", "1", *extra])
    return w.main()


@pytest.mark.parametrize("value, expected, warnings", [
    ({"matcher": "Bash", "hooks": []}, [], 1),
    ("guard", [], 1),
    ([], [], 0),
    ([{"matcher": "Bash"}], [{"matcher": "Bash"}], 0),
])
def test_guard_hooks_warns_when_not_a_list(tmp_path, monkeypatch, value, expected, warnings):
    seen = []
    monkeypatch.setattr(w, "warn_once", seen.append)
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"hooks": {"PreToolUse": value}}), encoding="utf-8")
    assert w.guard_hooks(settings) == expected
    assert len(seen) == warnings
    assert all("no guard hooks from it apply" in message for message in seen)


@pytest.mark.parametrize("count, hashed_count", [(1, 0), (2, 2)])
def test_only_several_folders_are_hashed(tmp_path, monkeypatch, count, hashed_count):
    folders = [tmp_path / f"w{i}" for i in range(count)]
    hashed, started = [], []

    def key(folder, keep, stop=None):
        hashed.append(folder)
        return "same"

    def listed(cmd, folder, timeout=120):
        started.append(folder)
        return ["kept", "other"]

    monkeypatch.setattr(w, "skill_set_key", key)
    monkeypatch.setattr(w, "listed_skills", listed)
    assert w.discover_hidden(["claude"], folders, ["kept"], 1) == [["other"]] * count
    assert len(hashed) == hashed_count
    assert started == folders[:1]


def test_timeout_above_the_platform_limit_is_refused(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as stopped:
        call_main(monkeypatch, tmp_path, "--timeout", str(int(threading.TIMEOUT_MAX) + 1))
    assert stopped.value.code == 2
    assert "--timeout must be at most" in capsys.readouterr().err


def test_timeout_at_the_platform_limit_is_accepted(tmp_path, monkeypatch, capsys):
    assert call_main(monkeypatch, tmp_path, "--timeout", str(int(threading.TIMEOUT_MAX))) == 5
    assert "claude CLI is not on PATH" in capsys.readouterr().err


def test_wrong_confirm_count_is_refused_for_few_folders(tmp_path, monkeypatch, capsys):
    assert call_main(monkeypatch, tmp_path, "--confirm-count", "19") == 5
    err = capsys.readouterr().err
    assert "1 workers would start; pass --confirm-count 1 to go ahead" in err
    assert "not on PATH" not in err


@pytest.mark.parametrize("extra", [(), ("--confirm-count", "1")])
def test_absent_or_right_confirm_count_goes_on(tmp_path, monkeypatch, capsys, extra):
    assert call_main(monkeypatch, tmp_path, *extra) == 5
    err = capsys.readouterr().err
    assert "claude CLI is not on PATH" in err
    assert "workers would start" not in err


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


def test_relative_dirs_exclude_memory_files_above_the_launch_folder(tmp_path, monkeypatch):
    launch = tmp_path / "top" / "launch"
    (launch / "work" / "x").mkdir(parents=True)
    monkeypatch.chdir(launch)
    found = tw.ancestor_excludes([Path("work/x")])
    assert (tmp_path.resolve() / "top" / "CLAUDE.md").as_posix() in found
    assert all(Path(p).is_absolute() for p in found)


def test_a_worker_folder_keeps_its_own_memory_files(tmp_path):
    outer, inner = tmp_path / "work", tmp_path / "work" / "a"
    inner.mkdir(parents=True)
    found = tw.ancestor_excludes([outer, inner])
    inside = [p for p in found if Path(p).is_relative_to(outer.resolve())]
    assert inside == []
    assert (tmp_path.resolve() / "CLAUDE.md").as_posix() in found


def test_rules_above_a_worker_are_left_out_and_its_own_are_kept(tmp_path):
    job = tmp_path / "top" / "job"
    for folder in (tmp_path / "top", job):
        (folder / ".claude" / "rules").mkdir(parents=True)
    found = tw.parent_memory_files([job])
    top = tmp_path.resolve() / "top"
    assert (top / ".claude" / "rules").as_posix() + "/**" in found, "a rules folder above the worker still loads"
    assert not [p for p in found if Path(p).is_relative_to(top / "job")]


def test_rules_under_a_folder_with_glob_characters_are_left_out(tmp_path):
    # With the plain name in the pattern, a real worker under "odd [x] (y)" still read the rules above it.
    top = tmp_path / "odd [x] (y) {z}"
    (top / "job").mkdir(parents=True)
    (top / ".claude" / "rules").mkdir(parents=True)
    (top / "CLAUDE.md").write_text("outside", encoding="utf-8")
    found = [p for p in tw.parent_memory_files([top / "job"]) if "odd" in p]
    assert found == [tmp_path.resolve().as_posix() + "/odd ?x? ?y? ?z?/.claude/rules/**",
                     (top.resolve() / "CLAUDE.md").as_posix()]


@pytest.mark.parametrize("raw", [b"", b'{"skillOverrides": {"kept": "of', "{}".encode("utf-16")],
                         ids=["empty", "half-written", "utf-16"])
@pytest.mark.parametrize("call", ["hide", "unhide"])
def test_unreadable_settings_name_the_file(tmp_path, raw, call):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_bytes(raw)
    with pytest.raises(ValueError) as caught:
        tw.hide_skills(tmp_path, ["x"]) if call == "hide" else tw.unhide_skills(tmp_path, ["kept"])
    assert str(path) in str(caught.value)
    assert path.read_bytes() == raw   # left as it was


def test_unhide_names_a_settings_file_that_is_not_an_object(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        tw.unhide_skills(tmp_path, ["kept"])
    assert str(path) in str(caught.value)


@pytest.mark.parametrize("call", ["hide", "unhide"])
def test_full_disk_leaves_the_folder_settings_whole(tmp_path, monkeypatch, call):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    kept = {"permissions": {"deny": ["Bash(rm:*)"]}, "skillOverrides": {"kept": "off"}}
    path.write_text(json.dumps(kept), encoding="utf-8")
    full_disk(monkeypatch)
    with pytest.raises(OSError):
        tw.hide_skills(tmp_path, ["x"]) if call == "hide" else tw.unhide_skills(tmp_path, ["kept"])
    monkeypatch.undo()
    assert json.loads(path.read_text(encoding="utf-8")) == kept
    assert os.listdir(path.parent) == ["settings.json"]   # no temporary file left behind


def test_settings_are_still_written_and_keep_other_settings(tmp_path):
    path = tmp_path / ".claude" / "settings.json"
    tw.hide_skills(tmp_path, ["x"])   # no .claude yet
    assert json.loads(path.read_text(encoding="utf-8")) == {"skillOverrides": {"x": "off"}}
    path.write_text(json.dumps({"hooks": {}, "skillOverrides": {"x": "off", "y": "off"}}), encoding="utf-8")
    tw.unhide_skills(tmp_path, ["x"])
    assert json.loads(path.read_text(encoding="utf-8")) == {"hooks": {}, "skillOverrides": {"y": "off"}}
    assert path.read_text(encoding="utf-8").endswith("}\n")
    assert os.listdir(path.parent) == ["settings.json"]


def test_turn_count_inference_also_counts_the_tool_calls():
    stdout = result_event(num_turns=5, permission_denials=[{"tool_name": "Bash", "tool_use_id": "t1"}])
    outer, info = tw.worker_result(stdout)
    assert info["refusals_inferred"] is True and info["refused"] == 1
    assert info["tool_calls"] == 4   # 3 taken as worked + 1 refused, as the row's own refusal count says


def test_failed_write_keeps_the_earlier_result_file(tmp_path, monkeypatch):
    (tmp_path / "result.json").write_text('{"result": "earlier"}', encoding="utf-8")
    before = tw.folder_marks(tmp_path)
    full_disk(monkeypatch)
    with pytest.raises(OSError):
        tw.save_files(tmp_path, {"result.json": '{"result": "new"}'}, before)
    monkeypatch.undo()
    assert os.listdir(tmp_path) == ["result.json"]   # no cut-off file and no temporary file
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_save_files_still_replaces_and_never_writes_through_a_link(tmp_path):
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


def old_files(folder: Path) -> None:
    (folder / "result.json").write_text('{"result": "earlier"}', encoding="utf-8")
    (folder / "stderr.txt").write_text("earlier stderr", encoding="utf-8")


def test_a_started_worker_leaves_no_earlier_result_that_reads_as_current(tmp_path, monkeypatch):
    old_files(tmp_path)
    seen = {}

    def killed_mid_run(cmd, **kwargs):   # the launcher dies here: nothing after run_tree runs
        seen["names"] = sorted(os.listdir(tmp_path))
        raise KeyboardInterrupt

    monkeypatch.setattr(tw, "run_tree", killed_mid_run)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    with pytest.raises(KeyboardInterrupt):
        tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    assert seen["names"] == ["prev-result.json", "prev-stderr.txt"]
    assert sorted(os.listdir(tmp_path)) == ["prev-result.json", "prev-stderr.txt"]
    assert json.loads((tmp_path / "prev-result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_a_finished_run_removes_what_it_set_aside(tmp_path, monkeypatch):
    old_files(tmp_path)
    (tmp_path / "prev-result.json").write_text("from an interrupted run", encoding="utf-8")
    done = tw.subprocess.CompletedProcess([], 0, result_event(num_turns=1), "")
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: done)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    assert row["ok"] is True and row["error"] is None
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["result"] == "done"


def test_a_finished_run_removes_what_an_interrupted_run_left_aside(tmp_path, monkeypatch):
    (tmp_path / "prev-result.json").write_text("from an interrupted run", encoding="utf-8")
    (tmp_path / "prev-stderr.txt").write_text("from an interrupted run", encoding="utf-8")
    done = tw.subprocess.CompletedProcess([], 0, result_event(num_turns=1), "")
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: done)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    assert row["ok"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]


def test_a_worker_not_started_keeps_its_earlier_answer(tmp_path, monkeypatch):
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


WAITS = [sys.executable, "-c", "import sys; sys.stdin.read()"]   # a free stand-in for the worker


def test_an_error_after_the_worker_started_does_not_claim_zero_cost(tmp_path, monkeypatch):
    def pipe_broke(self, input=None, timeout=None):   # the real bare.run_tree re-raises what communicate() raised
        raise OSError(errno.EPIPE, "Broken pipe")

    old_files(tmp_path)
    monkeypatch.setattr(tw.subprocess.Popen, "communicate", pipe_broke)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: dict(os.environ))
    row = tw.run_one(WAITS, tmp_path, "task", 20)
    monkeypatch.undo()
    assert row["ok"] is False
    assert row["cost_known"] is False and row["cost_usd"] is None
    assert "could not start" not in row["error"] and "Broken pipe" in row["error"]
    assert "result.json" not in os.listdir(tmp_path)   # the earlier answer does not read as this run's


def test_no_free_handle_for_the_pipes_is_a_worker_not_started(tmp_path, monkeypatch):
    def no_handles(self, stdin, stdout, stderr):   # Popen fails before any process exists, as with high --jobs
        raise OSError(errno.EMFILE, "Too many open files")

    old_files(tmp_path)
    monkeypatch.setattr(tw.subprocess.Popen, "_get_handles", no_handles)
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: dict(os.environ))
    row = tw.run_one(WAITS, tmp_path, "task", 20)
    monkeypatch.undo()
    assert "could not start the worker" in row["error"] and "Too many open files" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_a_folder_that_cannot_be_looked_at_is_not_sent(tmp_path, monkeypatch):
    def unreadable(folder):
        raise PermissionError(errno.EACCES, "Permission denied")

    old_files(tmp_path)
    started = []
    monkeypatch.setattr(tw, "folder_marks", unreadable)
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: started.append(cmd))
    monkeypatch.setattr(tw, "worker_env", lambda extra=None: {})
    row = tw.run_one(["claude", "-p"], tmp_path, "task", 5)
    monkeypatch.undo()
    assert started == []
    assert row["error"].startswith("not sent:") and "Permission denied" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True
    assert sorted(os.listdir(tmp_path)) == ["result.json", "stderr.txt"]
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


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


def test_skill_at_a_drive_root_is_refused(tmp_path, monkeypatch, capsys):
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
    assert stop.value.code == 2 and reached == []
    assert "drive or share root" in capsys.readouterr().err


def test_settings_file_is_removed_when_the_launch_stops_before_the_wave(tmp_path, monkeypatch):
    (tmp_path / "w").mkdir()
    written = []
    real = tw.write_worker_settings

    def noting(hooks, excludes, deny=None):
        written.append(real([{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}], excludes))
        return written[-1]

    def stopped(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(tw, "write_worker_settings", noting)
    monkeypatch.setattr(tw, "worker_cmd", stopped)
    try:
        with pytest.raises(KeyboardInterrupt):
            run_main(monkeypatch, tmp_path, ["--dirs", str(tmp_path / "w")])
        assert written and written[0] is not None and not written[0].exists()
    finally:
        for path in written:
            path.unlink(missing_ok=True)


def test_settings_that_cannot_be_written_start_no_worker(tmp_path, monkeypatch, capsys):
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
    assert code == 5 and reached == []
    err = capsys.readouterr().err
    assert "no worker started" in err and "apply to every worker" not in err
    assert os.listdir(temp) == []   # the half-written settings file is not left behind


def test_a_plain_file_where_the_skill_goes_is_cleared(tmp_path):
    dest = tmp_path / ".claude" / "skills" / "s"
    dest.parent.mkdir(parents=True)
    dest.write_text("half a copy", encoding="utf-8")
    assert tw.fresh_skill_folder(tmp_path, "s") == dest
    assert not os.path.lexists(dest)


def test_an_old_copy_with_a_read_only_file_is_cleared(tmp_path):
    dest = tmp_path / ".claude" / "skills" / "s"
    locked = dest / ".git" / "objects" / "ab"
    locked.parent.mkdir(parents=True)
    locked.write_text("blob", encoding="utf-8")
    os.chmod(locked, stat.S_IREAD)
    try:
        assert tw.fresh_skill_folder(tmp_path, "s") == dest
        assert not dest.exists()
    finally:
        if locked.exists():
            os.chmod(locked, stat.S_IWRITE)


def test_a_failure_the_handler_cannot_mend_stays_an_oserror(tmp_path, monkeypatch):
    """Model of shutil.rmtree's error call (shutil.py, _rmtree_safe_fd): func may be os.open, which takes more than a path."""
    dest = tmp_path / ".claude" / "skills" / "s"
    dest.mkdir(parents=True)

    def rmtree(path, onerror=None, onexc=None):
        try:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        except OSError as exc:
            onexc(os.open, str(path), exc) if onexc else onerror(os.open, str(path), sys.exc_info())

    monkeypatch.setattr(tw.shutil, "rmtree", rmtree)
    with pytest.raises(PermissionError):   # what main() catches; a TypeError would be a traceback
        tw.fresh_skill_folder(tmp_path, "s")


GUIDE = SCRIPTS.parent / "references" / "wide-waves.md"


def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def line_with(start: str) -> str:
    found = [line for line in guide().splitlines() if line.startswith(start)]
    assert len(found) == 1, f"{len(found)} lines start with {start!r}"
    return found[0]


def launch(tmp: Path, dirs: list[str], out: Path, probe, run_one=None):
    """One launcher run with a stand-in probe and worker: (exit code, stderr, rows now in out)."""
    (tmp / "t.md").write_text("Work in {DIR}", encoding="utf-8")
    argv = ["run_tool_worker.py", "--prompt-file", str(tmp / "t.md"), "--dirs", *dirs, "--model", "haiku",
            "--tools", "Read", "--budget-usd", "1", "--jobs", "1", "--pulse-seconds", "0", "--out", str(out)]
    err = io.StringIO()
    with mock.patch.object(tw.shutil, "which", lambda name: "/usr/bin/claude"), \
            mock.patch.object(tw, "probe", probe), mock.patch.object(tw, "run_one", run_one), \
            mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stderr", err):
        try:
            code = tw.main()
        except SystemExit as exc:
            code = exc.code
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    return code, err.getvalue(), rows


def folder(tmp: Path, name: str) -> str:
    (tmp / name).mkdir()
    return str(tmp / name)


def ok_probe(cmd, folder, timeout):
    return {"input_tokens": 6000, "cost_usd": 0}


# with one --out file per launch, "latest row" and "no row" must say which files they are read from.
def test_rerun_rule_names_every_out_file_of_the_wave():
    line = line_with("- Rerun only folders")
    assert "across all of this wave's `--out` files" in line
    assert "no row in any of them" in line
    assert "own file" in line and "keep the earlier files" in line


# the guide's "appends" claim. A reused --out keeps the old ok row beside the newer failure.
def test_launcher_appends_so_an_old_ok_row_stays_beside_a_newer_failure(tmp_path):
    b, out, results = folder(tmp_path, "b"), tmp_path / "live.jsonl", [True, False]

    def run_one(cmd, folder, template, timeout):
        ok = results.pop(0)
        return {"folder": str(folder), "ok": ok, "cost_usd": 0.01, "turns": 1, "report": "done",
                "error": None if ok else "failed"}

    first, _, _ = launch(tmp_path, [b], out, ok_probe, run_one)
    second, _, rows = launch(tmp_path, [b], out, ok_probe, run_one)
    assert (first, second) == (0, 10)
    assert [r["ok"] for r in rows] == [True, False]


# The launch examples must follow the one-file-per-launch advice themselves.
def test_each_launch_example_and_the_rerun_name_their_own_out_file():
    examples = re.findall(r'^python .*run_tool_worker\.py.* --out "([^"]+)"$', guide(), re.MULTILINE)
    assert len(examples) == 2 and len(set(examples)) == 2, examples
    rerun = re.search(r"such as `([^`]+)`", line_with("- Rerun only folders")).group(1)
    assert rerun not in examples


# A failed row is in the file of the launch that wrote it, not always live.jsonl.
def test_failure_lines_point_at_that_launchs_out_file():
    for start in ("- **Exit 10**", "- **Exit 11**"):
        line = line_with(start)
        assert "that launch's `--out` file" in line, line
        assert "live.jsonl" not in line, line


# A limit met by the probe exits 11 with no row at all, so the guide must say where to look.
def test_probe_limit_exits_11_with_no_row_and_the_guide_covers_it(tmp_path):
    out = tmp_path / "live.jsonl"

    def limited(cmd, folder, timeout):
        return {"error": "usage limit reached, resets 3pm", "limit_hit": True, "cost_usd": 0}

    code, err, rows = launch(tmp_path, [folder(tmp_path, "b")], out, limited)
    assert code == 11 and rows == []
    assert "no worker started: usage limit reached, resets 3pm" in err
    line = line_with("- **Exit 11**")
    assert "`no worker started`" in line and "no row" in line
    assert "ask the user when" in line   # no reset time printed: the wait is the user's call, not a guess


# The user may be unable to plug in, and a value may be null (not measured).
def test_power_line_gives_an_action_when_the_user_cannot_plug_in():
    line = line_with("- In the output, read `battery_saver`")
    assert "If the user cannot" in line and "`low`" in line
    assert "`null`" in line


def test_command_is_bare_and_keeps_permission_checks():
    cmd = tw.worker_cmd("sonnet", ["Bash", "Read"], False, 2.0, 50, "medium")
    assert "--dangerously-skip-permissions" not in cmd and "--allow-dangerously-skip-permissions" not in cmd
    assert cmd[cmd.index("--tools") + 1] == cmd[cmd.index("--allowedTools") + 1] == "Bash,Read"
    assert cmd[cmd.index("--setting-sources") + 1] == "" and "--disable-slash-commands" in cmd
    assert cmd[cmd.index("--mcp-config") + 1] == '{"mcpServers":{}}' and "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--effort") + 1] == "medium" and cmd[cmd.index("--max-budget-usd") + 1] == "2.0"


def test_skills_on_loads_project_skills_and_adds_the_skill_tool():
    tools = tw.tool_list("Bash,Read", True)
    assert tools[0] == "Skill"
    cmd = tw.worker_cmd("haiku", tools, True, 1.0, 10)
    assert cmd[cmd.index("--setting-sources") + 1] == "project" and "--disable-slash-commands" not in cmd
    assert "--effort" not in cmd


GROUPS = [{"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": 'pwsh -File "C:/a b/guard.ps1"'}]}]


def _settings(tmp_path, data) -> Path:
    p = tmp_path / "settings.json"
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


def test_guard_hooks_reads_only_the_pretooluse_groups(tmp_path):
    assert tw.guard_hooks(_settings(tmp_path, {"hooks": {"PreToolUse": GROUPS, "Stop": [{"hooks": []}]}})) == GROUPS


@pytest.mark.parametrize("data", [{"model": "x"}, "{not json", {"hooks": {"PreToolUse": {"a": 1}}}, [1, 2], None])
def test_guard_hooks_is_empty_for_no_hooks_or_a_bad_file(tmp_path, data):
    assert tw.guard_hooks(tmp_path / "nope.json" if data is None else _settings(tmp_path, data)) == []


def test_guard_settings_file_holds_only_the_guards_and_none_without_hooks():
    out = tw.write_guard_settings(GROUPS)
    try:
        assert json.loads(out.read_text(encoding="utf-8")) == {"hooks": {"PreToolUse": GROUPS}}
    finally:
        out.unlink()
    assert tw.write_guard_settings([]) is None


def test_empty_tool_list_points_to_run_oneshot():
    with pytest.raises(ValueError, match="run_oneshot.py"):
        tw.tool_list(" , ", False)


def _main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["run_tool_worker.py", *argv])
    monkeypatch.setattr(tw.shutil, "which", lambda name: "/usr/bin/claude")
    try:
        code = tw.main()
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().err


def _base(tmp_path, n=1):
    (tmp_path / "t.md").write_text("Work in {DIR} ({NAME})")
    dirs = []
    for i in range(n):
        d = tmp_path / f"w{i}"
        d.mkdir()
        dirs.append(str(d))
    return ["--prompt-file", str(tmp_path / "t.md"), "--dirs", *dirs, "--model", "sonnet",
            "--tools", "Bash", "--budget-usd", "1", "--jobs", "2"]


def _no_start(monkeypatch):
    """A refusal that stopped refusing fails here, on an assertion, instead of starting a probe or a worker."""
    def started(*a, **k):
        raise AssertionError("the launcher went on to start claude")

    monkeypatch.setattr(tw, "probe", started)
    monkeypatch.setattr(tw, "run_tree", started)


def test_budget_and_model_are_required(monkeypatch, capsys, tmp_path):
    _no_start(monkeypatch)
    base = _base(tmp_path)
    no_budget = [x for i, x in enumerate(base) if x != "--budget-usd" and base[i - 1] != "--budget-usd"]
    code, err = _main(monkeypatch, capsys, *no_budget)
    assert code == 2 and "arguments are required: --budget-usd" in err   # exit 2 alone is any usage error
    code, err = _main(monkeypatch, capsys, *[("gpt-4" if x == "sonnet" else x) for x in base])
    assert code == 2 and "choose a worker model" in err


def test_many_folders_need_a_confirmed_count(monkeypatch, capsys, tmp_path):
    _no_start(monkeypatch)
    code, err = _main(monkeypatch, capsys, *_base(tmp_path, 11))
    assert code == 5 and "--confirm-count 11" in err


def test_runs_each_folder_and_fills_the_template(monkeypatch, capsys, tmp_path):
    seen = []
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})

    def fake_run(cmd, cwd=None, input="", **k):
        seen.append((input, Path(cwd).name))
        reply = {"is_error": False, "result": "VERDICT: WORKS", "num_turns": 3, "total_cost_usd": 0.5}
        return type("P", (), {"stdout": json.dumps(reply), "stderr": "", "returncode": 0})()

    # run_tree, not subprocess.run: since 1.2.0 a worker starts through run_tree, which can stop its whole tree.
    monkeypatch.setattr(tw, "run_tree", fake_run)
    out = tmp_path / "o.jsonl"
    code, err = _main(monkeypatch, capsys, *_base(tmp_path, 2), "--out", str(out))
    assert code == 0 and len(seen) == 2
    # The whole prompt: the folder's name is also the end of its path, so "name in prompt" holds with {NAME} unfilled.
    assert sorted(seen) == [(f"Work in {(tmp_path / n).resolve()} ({n})", n) for n in ("w0", "w1")]
    rows = [json.loads(l) for l in out.read_text().splitlines()]
    assert all(r["ok"] and r["report"] == "VERDICT: WORKS" for r in rows)
    assert (tmp_path / "w0" / "result.json").is_file()


def test_skills_to_hide_keeps_only_the_named():
    assert tw.skills_to_hide(["alpha", "beta", "dataviz"], ["alpha"]) == ["beta", "dataviz"]


def test_skills_to_hide_refuses_a_name_that_is_not_listed():
    with pytest.raises(ValueError, match="alpah"):
        tw.skills_to_hide(["alpha", "beta"], ["alpah"])


def test_hide_skills_merges_into_existing_settings(tmp_path):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(json.dumps({"env": {"A": "1"}, "skillOverrides": {"x": "off"}}), encoding="utf-8")
    tw.hide_skills(tmp_path, ["beta"])
    data = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert data == {"env": {"A": "1"}, "skillOverrides": {"x": "off", "beta": "off"}}


def test_hide_skills_creates_the_settings_file(tmp_path):
    tw.hide_skills(tmp_path, ["beta"])
    assert json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8")) == {"skillOverrides": {"beta": "off"}}


def _skill(tmp_path, name):
    folder = tmp_path / "skills" / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\n", encoding="utf-8")
    return str(folder)


def _system_prompt(monkeypatch, capsys, *argv):
    """The system prompt the launcher would start its workers with."""
    seen = []
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0})
    monkeypatch.setattr(tw, "listed_skills", lambda cmd, folder, timeout=120: ["retro", "deepread", "other"])
    monkeypatch.setattr(tw, "run_one", lambda cmd, *a: seen.append(cmd) or {"ok": True, "cost_usd": 0, "turns": 1})
    code, err = _main(monkeypatch, capsys, *argv)
    assert code == 0, err
    return seen[0][seen[0].index("--system-prompt") + 1]


def test_a_skill_given_with_skill_is_named_to_the_worker(monkeypatch, capsys, tmp_path):
    # The df skills that ask first go on in a headless run only when the task names them, and a worker cannot
    # see the launcher's options. Without this it skips a skill the user gave it by name.
    prompt = _system_prompt(monkeypatch, capsys, *_base(tmp_path),
                            "--skill", _skill(tmp_path, "retro"), "--skill", _skill(tmp_path, "deepread"))
    assert prompt.startswith(tw.SYSTEM_PROMPT)
    assert "The task names these skills: retro, deepread." in prompt
    assert "other" not in prompt.split("The task names these skills:")[1].split(".")[0]


def test_without_skill_no_skill_is_named(monkeypatch, capsys, tmp_path):
    assert _system_prompt(monkeypatch, capsys, *_base(tmp_path), "--skills", "on") == tw.SYSTEM_PROMPT


def _pulse_run(monkeypatch, capsys, tmp_path, *extra, hold="w0"):
    """Two workers, one after the other, on a pulse clock the test owns: (the pulse lines, the waits the pulse asked for).

    The clock ticks once, and only while the held worker runs; that worker ends when a pulse line names it. No
    wall-clock interval races the worker threads, so a loaded machine changes nothing. hold=None holds no worker."""
    beat, running, real_print, waits = threading.Event(), threading.Event(), print, []

    def spy(*args, **kw):
        real_print(*args, **kw)
        if args and f"still running: {hold} " in str(args[0]):   # a line that names another worker frees nobody
            beat.set()

    class Clock(threading.Event):
        """The launcher's pulse timer: its wait with a time is one pulse interval."""
        def wait(self, timeout=None):
            if timeout is None:
                return super().wait()
            waits.append(timeout)
            if len(waits) > 1:
                return super().wait()   # after the one tick: only the end of the wave
            while not running.wait(0.01):
                if self.is_set():
                    return True
            return self.is_set()

    # Only the launcher's own view of threading: bare.py and the test keep the real Event.
    clocked = types.SimpleNamespace(**{k: getattr(threading, k) for k in dir(threading) if not k.startswith("__")})
    clocked.Event = Clock
    monkeypatch.setattr(tw, "threading", clocked)
    monkeypatch.setattr(tw, "print", spy, raising=False)
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0})

    def held(cmd, folder, *a):
        if folder.name == hold:
            running.set()
            beat.wait(10)   # never reached with a working pulse: only keeps a broken one from hanging the test
        return {"ok": True, "cost_usd": 0.5, "turns": 1}

    monkeypatch.setattr(tw, "run_one", held)
    base = _base(tmp_path, 2)
    base[base.index("--jobs") + 1] = "1"
    code, err = _main(monkeypatch, capsys, *base, *extra)
    assert code == 0, err
    return [line for line in err.splitlines() if "still running" in line], waits


def test_a_long_run_gives_no_pulse(monkeypatch, capsys, tmp_path):
    lines, waits = _pulse_run(monkeypatch, capsys, tmp_path, "--pulse-seconds", "0.05")
    assert lines == ["run_tool_worker: still running: w0 0m; 0 of 2 finished, $0.00 so far"]
    assert waits[0] == 0.05


def test_the_pulse_drops_a_finished_worker_and_counts_it(monkeypatch, capsys, tmp_path):
    lines, _ = _pulse_run(monkeypatch, capsys, tmp_path, "--pulse-seconds", "0.05", hold="w1")
    assert lines == ["run_tool_worker: still running: w1 0m; 1 of 2 finished, $0.50 so far"]


def test_pulse_seconds_0_turns_the_pulse_off(monkeypatch, capsys, tmp_path):
    # Not silence over a held second: a 0 read as some long default interval is silent that long too.
    lines, waits = _pulse_run(monkeypatch, capsys, tmp_path, "--pulse-seconds", "0", hold=None)
    assert waits == [] and lines == []


def test_a_negative_pulse_is_refused(monkeypatch, capsys, tmp_path):
    code, err = _main(monkeypatch, capsys, *_base(tmp_path), "--pulse-seconds", "-1")
    assert code == 2 and "--pulse-seconds must be 0 or more" in err


@pytest.mark.parametrize("seconds, code", [("3600", 12), ("3601", 2), ("1e300", 2), ("inf", 2)])
def test_a_pulse_too_long_to_wait_for_is_accepted(monkeypatch, capsys, tmp_path, seconds, code):
    # Exit 12 is the stubbed load check, which keeps a real worker from starting when the value is accepted.
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 43000, "cost_usd": 0})
    got, err = _main(monkeypatch, capsys, *_base(tmp_path), "--pulse-seconds", seconds)
    assert got == code and ("--pulse-seconds must be 0 or more" in err) == (code == 2), err


def test_starts_under_isolated_python():
    # -I leaves the script's own folder off sys.path, so the launcher has to add it before importing bare.
    script = SCRIPTS / "run_tool_worker.py"
    proc = subprocess.run([sys.executable, "-I", "-B", str(script), "--help"], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr


def test_limit_hit_stops_further_starts(monkeypatch, capsys, tmp_path):
    started = []
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    reply = {"is_error": True, "subtype": "error", "result": "You've hit your usage limit"}

    def fake_run(*a, **k):
        started.append(1)
        return type("P", (), {"stdout": json.dumps(reply), "stderr": "", "returncode": 1})()

    monkeypatch.setattr(tw, "run_tree", fake_run)
    base = _base(tmp_path, 3)
    base[base.index("--jobs") + 1] = "1"
    code, err = _main(monkeypatch, capsys, *base)
    assert code == 11 and len(started) == 1 and "stopped on a limit, 2 not started" in err, err


def _stream_doer(*events):
    return "\n".join(json.dumps(e) for e in events)


def test_a_doer_saying_429_stops_the_wave(monkeypatch, capsys, tmp_path):
    # A doer stopped at max turns; its own last text, copied into the result, mentions 429. Not a limit.
    started = []
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    out = _stream_doer({"type": "assistant", "message": {"content": [{"type": "text", "text": "Added backoff for 429 and quota"}]}},
                  {"type": "result", "subtype": "error_max_turns", "is_error": True, "num_turns": 100})

    def fake_run(*a, **k):
        started.append(1)
        return type("P", (), {"stdout": out, "stderr": "", "returncode": 1})()

    monkeypatch.setattr(tw, "run_tree", fake_run)
    base = _base(tmp_path, 3)
    base[base.index("--jobs") + 1] = "1"
    code, err = _main(monkeypatch, capsys, *base)
    assert code == 10 and len(started) == 3, err


def test_a_limit_on_doer_stderr_still_stops(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    monkeypatch.setattr(tw, "run_tree", lambda *a, **k: type("P", (), {"stdout": "", "stderr": "Claude usage limit reached",
                                                                       "returncode": 1})())
    base = _base(tmp_path, 2)
    base[base.index("--jobs") + 1] = "1"
    code, err = _main(monkeypatch, capsys, *base)
    assert code == 11 and "1 not started" in err, err


@pytest.mark.parametrize("report, form", [
    ('{"verdict": "works"}', "whole"),
    ('I used the skill.\n```json\n{"verdict": "works"}\n```\nDone.', "embedded"),
    ("VERDICT: WORKS", None),
])
def test_row_does_not_say_where_the_json_answer_is(monkeypatch, capsys, tmp_path, report, form):
    # Additive field only; pass or fail is unchanged.
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    reply = {"is_error": False, "result": report, "num_turns": 3, "total_cost_usd": 0.5}
    monkeypatch.setattr(tw, "run_tree", lambda *a, **k: type("P", (), {"stdout": json.dumps(reply), "stderr": "",
                                                                       "returncode": 0})())
    out = tmp_path / "o.jsonl"
    code, err = _main(monkeypatch, capsys, *_base(tmp_path), "--out", str(out))
    row = json.loads(out.read_text())
    assert code == 0 and row["ok"] and row["report"] == report
    assert "answer_form" in row and row["answer_form"] == form


# The grandchild: appends a line to argv[1] every 0.2 s. It ends by itself after 20 s, so a failing run leaves
# nothing behind for long; that is longer than the worker's own 12 s, so a test can tell "killed" from "ended".
GRAND = r"""
import sys, time
end = time.time() + 20
while time.time() < end:
    with open(sys.argv[1], "a", encoding="utf-8") as f:
        f.write("tick\n")
    time.sleep(0.2)
"""


# The stand-in for claude. argv[1] is the mode, the rest the real command line (the prompt on stdin).
# "tree": start the grandchild on ticks.txt in the folder, then wait 12 s as a stuck agent would.
STAND_IN = r"""
import json, subprocess, sys, time
mode = sys.argv[1]
if mode == "tree":
    subprocess.Popen([sys.executable, "-c", %r, "ticks.txt"],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(12)
if mode == "tree-pipe":   # the grandchild keeps the worker's stdout and stderr open, as a shell's child can
    subprocess.Popen([sys.executable, "-c", %r, "ticks.txt"], stdin=subprocess.DEVNULL)
    time.sleep(12)
if mode == "partial":   # streams a start, two turns and a limit retry, then stalls until it is stopped
    for event in ({"type": "system", "subtype": "init", "session_id": "sess-partial-1"},
                  {"type": "assistant", "message": {"model": "claude-sonnet-x", "content": [{"type": "text", "text": "first half"}]}},
                  {"type": "assistant", "message": {"model": "claude-sonnet-x", "content": [{"type": "text", "text": "second half"}]}}):
        print(json.dumps(event), flush=True)
    print("429 Too Many Requests; retrying", file=sys.stderr, flush=True)
    time.sleep(12)
if mode == "timed":   # its own start and end time, around 1.5 s of work
    start = time.time()
    time.sleep(1.5)
    with open("times.json", "w", encoding="utf-8") as f:
        json.dump({"start": start, "end": time.time()}, f)
print(json.dumps({"is_error": False, "subtype": "success", "result": "done", "num_turns": 1, "total_cost_usd": 0.01}))
""" % (GRAND, GRAND)


def size(path: Path) -> int:
    return path.stat().st_size if path.exists() else 0


def most_at_once(spans) -> int:
    """The most (start, end) spans open at one moment."""
    edges = sorted([(s, 1) for s, _ in spans] + [(e, -1) for _, e in spans], key=lambda x: (x[0], x[1]))
    most = now = 0
    for _, step in edges:
        now += step
        most = max(most, now)
    return most


def wait_for(cond, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Wave(unittest.TestCase):
    """Runs main() on n folders with the load check passed and claude stood in for."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        for target, name, value in ((tw.shutil, "which", lambda name: "/usr/bin/claude"),
                                    (tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0})):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        (self.dir / "t.md").write_text("Work in {DIR}", encoding="utf-8")

    def folders(self, names, keys=None):
        dirs = []
        for i, name in enumerate(names):
            d = self.dir / name
            d.mkdir()
            if keys and keys[i] is not None:
                (d / "KEY.txt").write_text(keys[i] + "\nsecond line is not the key\n", encoding="utf-8")
            dirs.append(str(d))
        return dirs

    def launch(self, dirs, *extra, jobs="2"):
        out = self.dir / "out.jsonl"
        argv = ["run_tool_worker.py", "--prompt-file", str(self.dir / "t.md"), "--dirs", *dirs, "--model", "sonnet",
                "--tools", "Bash", "--budget-usd", "1", "--jobs", jobs, "--confirm-count", str(len(dirs)),
                "--pulse-seconds", "0", "--out", str(out), *extra]
        err = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stderr", err):
            try:
                code = tw.main()
            except SystemExit as exc:
                code = exc.code
        rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
        return code, err.getvalue(), rows

    def stand_in(self, mode):
        """Swap claude for the stand-in child, which receives the real command line."""
        real = tw.worker_cmd
        p = mock.patch.object(tw, "worker_cmd", lambda *a, **k: [sys.executable, "-c", STAND_IN, mode, *real(*a, **k)[1:]])
        p.start()
        self.addCleanup(p.stop)

    def recorder(self, seconds=0.3, on_start=None):
        """Swap run_one for an in-process stand-in that notes when the launcher started each folder. seconds is
        how long each works: a number, or {folder name: number}. Returns the list it fills with
        [folder name, start, end] in start order."""
        log, log_lock = [], threading.Lock()

        def fake(cmd, folder, template, timeout):
            with log_lock:
                entry = [folder.name, time.monotonic(), None]
                log.append(entry)
            if on_start:
                on_start(folder.name)
            time.sleep(seconds[folder.name] if isinstance(seconds, dict) else seconds)
            entry[2] = time.monotonic()
            return {"folder": str(folder), "ok": True, "cost_usd": 0.01, "turns": 1, "report": "done", "error": None}

        p = mock.patch.object(tw, "run_one", fake)
        p.start()
        self.addCleanup(p.stop)
        return log

    def assert_stopped_growing(self, ticks: Path):
        self.assertGreater(size(ticks), 0, "the grandchild never ran")
        before = size(ticks)
        time.sleep(1.0)   # five ticks' time
        self.assertEqual(size(ticks), before, "the grandchild is still running")


class PerKey(Wave):
    def test_never_more_than_n_of_one_key_at_once(self):
        self.stand_in("timed")
        keys = ["A", "A", "A", "A", "B", "B"]
        dirs = self.folders([f"w{i}" for i in range(6)], keys)
        code, err, rows = self.launch(dirs, "--key-file", "KEY.txt", "--per-key", "2", jobs="4")
        self.assertEqual(code, 0, err)
        spans = {d: json.loads((Path(d) / "times.json").read_text(encoding="utf-8")) for d in dirs}
        of_a = [(spans[d]["start"], spans[d]["end"]) for d, k in zip(dirs, keys) if k == "A"]
        self.assertEqual(most_at_once(of_a), 2, "key A: the cap is 2, and 2 should have run together")
        self.assertGreaterEqual(most_at_once([(s["start"], s["end"]) for s in spans.values()]), 3,
                                "the other key should have used the free slots")

    def test_each_row_carries_its_key(self):
        self.recorder(0)
        dirs = self.folders(["w0", "w1"], ["proj-a", None])
        code, err, rows = self.launch(dirs, "--key-file", "KEY.txt", "--per-key", "1")
        self.assertEqual(code, 0, err)
        # A folder without the key file is its own key: its path.
        self.assertEqual(sorted(r["key"] for r in rows), sorted(["proj-a", str(Path(dirs[1]).resolve())]))

    def test_a_row_has_no_key_without_key_file(self):
        self.recorder(0)
        code, err, rows = self.launch(self.folders(["w0"]))
        self.assertEqual(code, 0, err)
        self.assertNotIn("key", rows[0])

    def test_a_freed_slot_goes_to_the_first_waiting_folder_under_its_cap(self):
        log = self.recorder({"a1": 0.3, "b1": 1.5, "a2": 0.1, "c1": 0.1})
        dirs = self.folders(["a1", "a2", "b1", "c1"], ["A", "A", "B", "C"])
        code, err, _ = self.launch(dirs, "--key-file", "KEY.txt", "--per-key", "1", jobs="2")
        self.assertEqual(code, 0, err)
        # a2 waits for a1 (same key); b1 takes the free slot; when a1 ends (well before b1), a2 comes before c1,
        # as in the folder order. a1 and b1 start in two threads at the same moment, so either may be noted first.
        names = [name for name, *_ in log]
        self.assertEqual(sorted(names[:2]), ["a1", "b1"])
        self.assertEqual(names[2:], ["a2", "c1"])

    def test_folder_order_is_kept_without_keys(self):
        log = self.recorder(0.05)
        code, err, _ = self.launch(self.folders(["w2", "w0", "w1"]), jobs="1")
        self.assertEqual(code, 0, err)
        self.assertEqual([name for name, *_ in log], ["w2", "w0", "w1"])


class Control(Wave):
    """--control FILE: re-read while the wave runs (every 0.1 s here instead of about once a second)."""

    def setUp(self):
        super().setUp()
        p = mock.patch.object(tw, "CONTROL_EVERY", 0.1)
        p.start()
        self.addCleanup(p.stop)
        self.control = self.dir / "control.json"

    def set_control(self, data):
        tmp = self.control.with_suffix(".tmp")
        tmp.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.control)

    def launcher_starts(self):
        """The launcher's own start times, the ones its stagger counts from: its clock is swapped for one that notes
        the first reading each worker thread takes, which is job() setting last_start. A later reading in the same
        thread (an elapsed time, say) is no start. The scheduler runs in the main thread, and --pulse-seconds 0
        starts no pulse thread."""
        starts, seen = [], set()   # seen holds the thread objects, so no id is used twice

        class Clock:
            def __getattr__(self, name):
                return getattr(time, name)

            @staticmethod
            def monotonic():
                now = time.monotonic()
                me = threading.current_thread()
                if me is not threading.main_thread() and me not in seen:
                    seen.add(me)
                    starts.append(now)
                return now

        p = mock.patch.object(tw, "time", Clock())
        p.start()
        self.addCleanup(p.stop)
        return starts

    def changes(self, err):
        return [line for line in err.splitlines() if line.startswith("run_tool_worker: control: ")]

    def test_jobs_widens_a_running_wave(self):
        log = self.recorder({"w0": 1.5, "w1": 1.0, "w2": 1.0, "w3": 1.0},
                            on_start=lambda name: name == "w0" and self.set_control({"jobs": 3}))
        code, err, rows = self.launch(self.folders(["w0", "w1", "w2", "w3"]), "--control", str(self.control), jobs="1")
        self.assertEqual(code, 0, err)
        self.assertEqual(most_at_once([(s, e) for _, s, e in log]), 3)
        self.assertEqual(self.changes(err), ["run_tool_worker: control: jobs 1 -> 3"])
        self.assertEqual(len(rows), 4, "--out keeps one line per worker")

    def test_per_key_raises_a_running_cap(self):
        log = self.recorder(1.0, on_start=lambda name: name == "w0" and self.set_control({"per_key": 2}))
        dirs = self.folders(["w0", "w1", "w2"], ["A", "A", "A"])
        code, err, _ = self.launch(dirs, "--key-file", "KEY.txt", "--per-key", "1", "--control", str(self.control),
                                   jobs="3")
        self.assertEqual(code, 0, err)
        self.assertEqual(most_at_once([(s, e) for _, s, e in log]), 2)
        self.assertEqual(self.changes(err), ["run_tool_worker: control: per_key 1 -> 2"])

    def test_stagger_from_the_control_file(self):
        self.set_control({"stagger": 0.4})
        self.recorder(2.5)

        class LateW0(threading.Thread):   # planted skew: w0's thread runs 0.1 s late, as on a busy PC
            def run(self):
                if any(getattr(arg, "name", None) == "w0" for arg in self._args):
                    time.sleep(0.1)   # before job() notes the start, so a stagger counted from the scheduler is short
                super().run()

        class Threads:
            Thread = LateW0

            def __getattr__(self, name):
                return getattr(threading, name)

        p = mock.patch.object(tw, "threading", Threads())
        p.start()
        self.addCleanup(p.stop)
        starts = self.launcher_starts()
        code, err, _ = self.launch(self.folders(["w0", "w1", "w2"]), "--control", str(self.control), jobs="3")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(starts), 3, starts)
        steps = [b - a for a, b in zip(starts, starts[1:])]
        self.assertTrue(all(g >= 0.4 - 1e-9 for g in steps), steps)
        self.assertEqual(self.changes(err), ["run_tool_worker: control: stagger 0 -> 0.4"])

    def test_pause_starts_nothing_new_and_lets_running_workers_finish(self):
        resumed, resumer = [], []

        def resume_later():   # well after w0 has finished, so the pause alone holds w1 back
            time.sleep(2.0)
            resumed.append(time.monotonic())
            self.set_control({"pause": False})

        def on_start(name):
            if name == "w0":
                self.set_control({"pause": True})
                resumer.append(threading.Thread(target=resume_later, name="resume-later", daemon=True))
                resumer[0].start()

        log = self.recorder({"w0": 1.0, "w1": 0.1}, on_start=on_start)
        code, err, rows = self.launch(self.folders(["w0", "w1"]), "--control", str(self.control), jobs="1")
        self.assertEqual(code, 0, err)
        self.assertTrue(all(r["ok"] for r in rows) and len(rows) == 2, rows)
        # A launcher that ignores the pause is back before the resume: wait for it, so the lines below can say so
        # and nothing writes into the temp folder after the test.
        for t in resumer:
            t.join(10)
        self.assertEqual(len(resumed), 1, "the resume never ran")
        self.assertLess(log[0][2], resumed[0], "w0 should have finished during the pause")
        self.assertGreaterEqual(log[1][1], resumed[0], "w1 started during the pause")
        self.assertEqual(self.changes(err), ["run_tool_worker: control: pause false -> true",
                                             "run_tool_worker: control: pause true -> false"])

    def test_a_missing_control_file_is_one_warning(self):
        self.recorder(0.5)
        code, err, rows = self.launch(self.folders(["w0", "w1"]), "--control", str(self.control), jobs="1")
        self.assertEqual(code, 0, err)
        self.assertEqual(len([line for line in err.splitlines() if "control file" in line]), 1, err)
        self.assertEqual(len(rows), 2)

    def test_bad_json_is_one_warning_and_changes_nothing(self):
        # The file goes bad after it widened the wave, as a half-written one would: the width must stay.
        self.set_control({"jobs": 2})
        log = self.recorder(0.5, on_start=lambda name: name == "w0" and self.set_control("{not json"))
        code, err, _ = self.launch(self.folders(["w0", "w1", "w2", "w3"]), "--control", str(self.control), jobs="1")
        self.assertEqual(code, 0, err)
        self.assertEqual(len([line for line in err.splitlines() if "control file" in line]), 1, err)
        self.assertEqual(self.changes(err), ["run_tool_worker: control: jobs 1 -> 2"])
        # The last two start about five bad reads later; the first two alone would be 2 whatever a bad read did.
        self.assertEqual(most_at_once([(s, e) for _, s, e in log[2:]]), 2)

    def test_bad_values_are_one_warning_each_and_good_ones_apply(self):
        self.set_control({"jobs": 17, "stagger": -1, "pause": "yes", "per_key": 2, "width": 4})
        log = self.recorder(0.5, on_start=lambda name: name == "w1" and self.set_control(
            {"jobs": 2, "stagger": -1, "pause": "yes", "per_key": 2, "width": 4}))
        code, err, _ = self.launch(self.folders(["w0", "w1", "w2", "w3"]), "--control", str(self.control), jobs="1")
        self.assertEqual(code, 0, err)
        warnings = [line for line in err.splitlines() if "control file" in line]
        self.assertEqual(len(warnings), 5, err)   # jobs 17, stagger -1, pause "yes", per_key without --key-file, width
        for word in ("jobs", "stagger", "pause", "per_key", "width"):
            self.assertTrue(any(word in w for w in warnings), (word, warnings))
        self.assertEqual(self.changes(err), ["run_tool_worker: control: jobs 1 -> 2"])
        self.assertEqual(most_at_once([(s, e) for _, s, e in log[:2]]), 1, "jobs 17 was refused: w0 ran alone")
        self.assertEqual(most_at_once([(s, e) for _, s, e in log]), 2, "jobs 2 was announced: w2 runs beside w1")


class TreeKill(Wave):
    def test_timeout_kills_the_grandchild(self):
        self.stand_in("tree")
        dirs = self.folders(["w0"])
        # 5 s: on a busy PC the two Python starts before the first tick took more than 1 s.
        code, err, rows = self.launch(dirs, "--timeout", "5", jobs="1")
        self.assertEqual([r["error"] for r in rows], ["timed out after 5s"], err)
        self.assertEqual(code, 10, err)
        self.assert_stopped_growing(Path(dirs[0]) / "ticks.txt")

    def test_timeout_returns_promptly_when_the_grandchild_holds_the_output_pipe(self):
        # Before 1.2.0 the launcher killed only the worker, then waited for its output pipe to close: with a
        # grandchild holding that pipe, it waited as long as the grandchild ran.
        self.stand_in("tree-pipe")
        dirs = self.folders(["w0"])
        t0 = time.monotonic()
        code, err, rows = self.launch(dirs, "--timeout", "5", jobs="1")
        self.assertLess(time.monotonic() - t0, 12, "the launcher waited for the grandchild")
        self.assertEqual([r["error"] for r in rows], ["timed out after 5s"], err)
        self.assert_stopped_growing(Path(dirs[0]) / "ticks.txt")

    def test_a_timeout_keeps_the_partial_output_and_replaces_an_old_result(self):
        self.stand_in("partial")
        dirs = self.folders(["w0"])
        old = Path(dirs[0]) / "result.json"
        old.write_text(json.dumps({"result": "an earlier run's report", "is_error": False}), encoding="utf-8")
        code, err, rows = self.launch(dirs, "--timeout", "5", jobs="1")
        row = rows[0]
        self.assertEqual(row["error"], "timed out after 5s", err)
        self.assertEqual(row["model_ids"], ["claude-sonnet-x"])
        self.assertEqual(row["partial_text"], "second half")
        self.assertEqual(row["session_id"], "sess-partial-1")
        self.assertTrue(row["limit_hit"], "a worker stuck on 429 retries should stop the wave")
        self.assertEqual(code, 11, err)
        saved = json.loads(old.read_text(encoding="utf-8"))
        self.assertTrue(saved.get("timed_out"), saved)
        self.assertNotEqual(saved.get("result"), "an earlier run's report")
        self.assertIn("429", (Path(dirs[0]) / "stderr.txt").read_text(encoding="utf-8"))

    @unittest.skipUnless(os.name == "nt", "the job object and its taskkill fallback are Windows only")
    def test_without_a_job_object_taskkill_stops_the_tree_and_says_so_once(self):
        class NoJobs:   # kernel32 as seen by the launcher, refusing to make a job object
            @staticmethod
            def CreateJobObjectW(*a):
                return None

        self.stand_in("tree")
        dirs = self.folders(["w0", "w1"])
        with mock.patch.object(tw.bare, "_kernel32", NoJobs()):
            code, err, rows = self.launch(dirs, "--timeout", "5", jobs="2")
        self.assertEqual([r["error"] for r in rows], ["timed out after 5s"] * 2, err)
        self.assertEqual(err.count("could not put a worker in a Windows job object"), 1, err)
        for d in dirs:
            self.assert_stopped_growing(Path(d) / "ticks.txt")

    def test_interrupt_kills_the_grandchild(self):
        import _thread
        self.stand_in("tree")
        dirs = self.folders(["w0"])
        ticks = Path(dirs[0]) / "ticks.txt"

        started = []

        def interrupt():
            started.append(wait_for(lambda: size(ticks) > 0))
            if started[0]:
                _thread.interrupt_main()

        sender = threading.Thread(target=interrupt, daemon=True)
        sender.start()
        t0 = time.monotonic()
        interrupted = False
        try:
            self.launch(dirs, "--timeout", "15", jobs="1")   # a missed interrupt ends as a timeout, not a hang
            sender.join(15)   # an interrupt sent just as the launcher returned lands here
        except KeyboardInterrupt:
            interrupted = True
        self.assertEqual(started, [True], "the grandchild never started")
        self.assertTrue(interrupted, "KeyboardInterrupt not raised")
        self.assertLess(time.monotonic() - t0, 8, "the launcher waited for its worker instead of stopping it")
        self.assert_stopped_growing(ticks)

    @unittest.skipUnless(os.name == "nt", "a launcher killed hard can clean up only through a Windows job object")
    def test_launcher_killed_hard_takes_the_tree_with_it(self):
        self.stop_launcher_and_check(lambda launcher: launcher.kill())

    @unittest.skipIf(os.name == "nt", "POSIX signals; on Windows a terminate is a hard kill, tested above")
    def test_sigterm_to_the_launcher_stops_the_tree(self):
        import signal
        self.stop_launcher_and_check(lambda launcher: launcher.send_signal(signal.SIGTERM))

    def stop_launcher_and_check(self, stop):
        """Run the launcher in its own process with the "tree" stand-in, stop it with stop(), check the grandchild."""
        dirs = self.folders(["w0"])
        ticks = Path(dirs[0]) / "ticks.txt"
        driver = r"""
import importlib.util, json, sys
launcher, stand_in, prompt, folder = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("run_tool_worker", launcher)
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)
tw.shutil.which = lambda name: "/usr/bin/claude"
tw.probe = lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0}
real = tw.worker_cmd
tw.worker_cmd = lambda *a, **k: [sys.executable, "-c", stand_in, "tree", *real(*a, **k)[1:]]
sys.argv = ["run_tool_worker.py", "--prompt-file", prompt, "--dirs", folder, "--model", "sonnet",
            "--tools", "Bash", "--budget-usd", "1", "--jobs", "1", "--pulse-seconds", "0"]
sys.exit(tw.main())
"""
        launcher = subprocess.Popen([sys.executable, "-c", driver, str(SCRIPTS / "run_tool_worker.py"), STAND_IN,
                                     str(self.dir / "t.md"), dirs[0]],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        try:
            self.assertTrue(wait_for(lambda: size(ticks) > 0), "the grandchild never started")
            stop(launcher)
            launcher.wait(15)
        finally:
            launcher.kill()
            launcher.wait()
        time.sleep(0.3)   # the system closes the dead launcher's handles
        self.assert_stopped_growing(ticks)


class Options(Wave):
    def test_jobs_16_is_accepted(self):
        # Exit 12 is the stubbed heavy load check: the value got past the option checks, and no worker starts.
        with mock.patch.object(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 43000, "cost_usd": 0}):
            code, err, _ = self.launch(self.folders(["w0"]), jobs="16")
        self.assertEqual(code, 12, err)

    def test_jobs_17_is_refused(self):
        code, err, _ = self.launch(self.folders(["w0"]), jobs="17")
        self.assertEqual(code, 2, err)
        self.assertIn("--jobs must be between 1 and 16", err)

    def test_per_key_without_key_file_is_exit_4(self):
        code, err, _ = self.launch(self.folders(["w0"]), "--per-key", "2")
        self.assertEqual(code, 4, err)
        self.assertIn("--per-key needs --key-file", err)


bare = tw.bare


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def test_a_retry_notice_the_run_recovered_from_is_not_a_limit():
    recovered = stream({"type": "system", "subtype": "api_retry", "error_status": 429, "error": "rate_limit"},
                       {"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
                       {"type": "result", "subtype": "error_max_turns", "is_error": True, "result": "Reached the turn cap of 14"})
    assert bare.limit_hit("", recovered) is False


def test_an_error_result_that_names_the_limit_still_stops_even_when_pretty_printed():
    assert bare.limit_hit("", stream({"type": "result", "is_error": True, "result": "Claude AI usage limit reached|1766400000"})) is True
    assert bare.limit_hit("", json.dumps({"is_error": True, "result": "You've hit your session limit"}, indent=2)) is True


@pytest.mark.parametrize("report, answer, recovered", [
    ('{"verdict": "works"}', {"verdict": "works"}, False),
    ('I used the skill.\n```json\n{"verdict": "works"}\n```\nDone.', {"verdict": "works"}, True),
    ("VERDICT: WORKS", None, None),
])
def test_json_answer_flag_adds_the_parsed_object_and_says_when_prose_was_dropped(monkeypatch, capsys, tmp_path, report, answer, recovered):
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    reply = {"is_error": False, "result": report, "num_turns": 3, "total_cost_usd": 0.5}
    monkeypatch.setattr(tw, "run_tree", lambda *a, **k: type("P", (), {"stdout": json.dumps(reply), "stderr": "", "returncode": 0})())
    out = tmp_path / "o.jsonl"
    code, _ = _main(monkeypatch, capsys, *_base(tmp_path), "--out", str(out), "--json-answer")
    row = json.loads(out.read_text())
    assert code == 0 and row["ok"] and row["report"] == report      # pass or fail is never changed by the flag
    if answer is None:
        assert "answer" not in row
    else:
        assert row["answer"] == answer and row["answer_recovered"] is recovered
        assert ("characters outside" in row.get("answer_note", "")) is recovered


def test_without_the_flag_no_parsed_object_is_added(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0.01})
    reply = {"is_error": False, "result": '{"verdict": "works"}', "num_turns": 3, "total_cost_usd": 0.5}
    monkeypatch.setattr(tw, "run_tree", lambda *a, **k: type("P", (), {"stdout": json.dumps(reply), "stderr": "", "returncode": 0})())
    out = tmp_path / "o.jsonl"
    code, _ = _main(monkeypatch, capsys, *_base(tmp_path), "--out", str(out))
    row = json.loads(out.read_text())
    assert code == 0 and "answer" not in row and row["answer_form"] == "whole"


def test_every_worker_is_told_it_is_a_bare_worker(monkeypatch):
    # A guard hook can read this to tell a worker from the user's own chat. Measured need: a "read my memory file
    # first" hook refused every worker's first tool call, and one worker of six never started.
    monkeypatch.setenv("PATH", "x")
    assert bare.worker_env()["BARE_AGENTS_WORKER"] == "1"
    monkeypatch.setenv("BARE_AGENTS_WORKER", "0")
    assert bare.worker_env()["BARE_AGENTS_WORKER"] == "1"


def _worker_row(tmp_path, monkeypatch, events):
    folder = tmp_path / "work"
    folder.mkdir()
    proc = SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)
    monkeypatch.setattr(tw, "run_tree", lambda cmd, **kwargs: proc)
    return tw.run_one(["claude"], folder, "task in {DIR}", 5)


_SWAP = {"type": "system", "subtype": "model_refusal_fallback", "trigger": "refusal", "direction": "retry", "scope": "session",
         "original_model": "claude-opus-5-6", "fallback_model": "claude-opus-4-8", "api_refusal_category": "cyber"}
_DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "done", "num_turns": 1, "stop_reason": "end_turn"}


def test_a_worker_whose_model_was_swapped_is_not_ok(tmp_path, monkeypatch):
    row = _worker_row(tmp_path, monkeypatch, [_SWAP, _DONE])
    assert row["ok"] is False and row["report"] == "done"
    assert row["model_swap"] == [{"from": "claude-opus-5-6", "to": "claude-opus-4-8", "why": "cyber"}]
    assert "claude-opus-4-8" in row["error"] and "not counted as done" in row["error"]
    saved = json.loads((tmp_path / "work" / "result.json").read_text(encoding="utf-8"))
    assert saved["model_swap"] == row["model_swap"]


def test_a_worker_with_a_helper_on_another_model_is_still_ok(tmp_path, monkeypatch):
    # A worker's own helper may run on another model: only the swap event counts for a worker.
    helper = {"type": "assistant", "parent_tool_use_id": "t1", "message": {"model": "claude-sonnet-5-6", "content": []}}
    main = {"type": "assistant", "message": {"model": "claude-opus-5-6", "content": [{"type": "text", "text": "done"}]}}
    row = _worker_row(tmp_path, monkeypatch, [main, helper, _DONE])
    assert row["ok"] is True and "model_swap" not in row
