"""Offline tests for run_tool_worker.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_run_tool_worker.py
"""
import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_tool_worker as tw  # noqa: E402


def test_f059_guard_hooks_survive_a_bom_and_bad_settings_warn(tmp_path, monkeypatch):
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


def test_f063_kept_skill_is_cleared_after_an_earlier_run_hid_it(tmp_path, monkeypatch):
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


def test_f065_huge_per_key_does_not_crash_read_control(tmp_path, capsys):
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


def test_f068_timeout_always_yields_a_row(tmp_path, monkeypatch):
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


def test_f071_different_skills_with_one_name_are_rejected(tmp_path, monkeypatch, capsys):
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


def test_f072_skill_copy_error_starts_no_worker(tmp_path, monkeypatch, capsys):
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


def test_f073_load_check_names_the_only_folder_it_measured(tmp_path, monkeypatch, capsys):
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


def test_f075_failed_row_write_raises_instead_of_hanging(tmp_path, monkeypatch):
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


def test_f077_no_stagger_uses_the_long_wait(tmp_path, monkeypatch):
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
