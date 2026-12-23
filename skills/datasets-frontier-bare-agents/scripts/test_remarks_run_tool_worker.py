import json
import sys
import threading

import pytest

import run_tool_worker as w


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
