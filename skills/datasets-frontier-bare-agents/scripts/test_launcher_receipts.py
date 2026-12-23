"""Offline launcher checks. All process boundaries use mocks and all settings are fixtures."""

import builtins
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_oneshot as reader  # noqa: E402
import run_tool_worker as worker  # noqa: E402


@pytest.fixture(autouse=True)
def never_launch(monkeypatch, tmp_path):
    def blocked(*args, **kwargs):
        pytest.fail("unexpected launch")

    monkeypatch.setattr(subprocess, "Popen", blocked)
    monkeypatch.setattr(worker, "worker_env", lambda: {})
    monkeypatch.setattr(reader.bare, "worker_env", lambda extra: {})
    monkeypatch.setattr(worker.shutil, "which", lambda name: "fixture/claude.cmd")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "login"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(worker.tempfile, "tempdir", str(tmp_path))


def reader_args(tmp_path):
    return [
        "--model",
        "haiku",
        "--budget-usd",
        "1",
        "--jobs",
        "1",
        "--prompt-file",
        str(tmp_path / "prompt"),
        "--packets-dir",
        str(tmp_path),
    ]


def worker_args(tmp_path, *dirs):
    return [
        "worker",
        "--model",
        "sonnet",
        "--budget-usd",
        "1",
        "--jobs",
        "1",
        "--prompt-file",
        str(tmp_path / "prompt"),
        "--tools",
        "Read",
        "--dirs",
        *map(str, dirs),
    ]


@pytest.mark.parametrize("empty", ["", " \t\r\n", "\ufeff   "])
def test_reject_empty_inputs_before_probe(tmp_path, monkeypatch, empty):
    prompt = tmp_path / "prompt"
    prompt.write_text(empty, encoding="utf8")
    (tmp_path / "first.md").write_text("valid")
    monkeypatch.setattr(sys, "argv", worker_args(tmp_path, tmp_path))
    monkeypatch.setattr(worker, "guard_hooks", lambda: pytest.fail("late refusal"))
    with pytest.raises(SystemExit) as stopped:
        worker.main()
    assert stopped.value.code == 2
    with pytest.raises(SystemExit):
        reader.main(reader_args(tmp_path))
    prompt.write_text("read")
    (tmp_path / "second.md").write_text(empty, encoding="utf8")
    for flags in ([], ["--plan"]):
        with pytest.raises(SystemExit):
            reader.main(reader_args(tmp_path) + flags)
    assert not (tmp_path / "answers").exists()


@pytest.mark.parametrize("nested", [True, False])
def test_overlap_refused_before_skill_copy(tmp_path, monkeypatch, nested):
    child = tmp_path / "child"
    child.mkdir()
    (child / "SKILL.md").write_text("skill")
    (tmp_path / "prompt").write_text("go")
    argv = worker_args(tmp_path, tmp_path)
    argv += [str(child), "--skills", "on"] if nested else ["--skill", str(child)]
    monkeypatch.setattr(sys, "argv", argv)
    if nested:
        assert worker.main() == 5
    else:
        with pytest.raises(SystemExit) as exc:
            worker.main()
        assert exc.value.code == 2
    assert not (tmp_path / ".claude").exists()


def test_launch_settings_are_temporary_and_no_memory_is_opened(tmp_path, monkeypatch):
    child = tmp_path / "work"
    child.mkdir()
    (tmp_path / "prompt").write_text("check")
    original = [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]
    config = tmp_path / "login"
    config.mkdir()
    settings = config / "settings.json"
    settings.write_text(json.dumps({"hooks": {"PreToolUse": original, "Stop": ["omit"]}}))
    before = settings.read_bytes()
    (tmp_path / "CLAUDE.md").write_text("parent")
    (tmp_path / "CLAUDE.local.md").write_text("parent local")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/CLAUDE.md").write_text("parent project")
    (child / "CLAUDE.md").write_text("worker-specific")
    real = Path.open

    def watched(self, *args, **kwargs):
        if self.name in ("CLAUDE.md", "CLAUDE.local.md"):
            pytest.fail("opened memory")
        return real(self, *args, **kwargs)

    # Path.open is one way in of several: the same check for open(), io.open, os.open and shutil's copies.
    def watch(module, name):
        route = getattr(module, name)

        def guarded(*args, **kwargs):
            for file in args[:2]:   # the path, and for a copy where it goes
                if isinstance(file, (str, os.PathLike)) and os.path.basename(os.fspath(file)) in ("CLAUDE.md", "CLAUDE.local.md"):
                    pytest.fail("opened memory")
            return route(*args, **kwargs)

        monkeypatch.setattr(module, name, guarded)

    for module, name in ((builtins, "open"), (io, "open"), (os, "open"), (shutil, "copyfile")):
        watch(module, name)

    seen = []

    def inspect(args, cmd, *rest):
        assert cmd[0] == "fixture/claude.cmd"
        assert cmd[cmd.index("--setting-sources") + 1] == "project"
        path = Path(cmd[cmd.index("--settings") + 1])
        seen.append(path)
        data = json.loads(path.read_bytes())
        assert data["hooks"] == {"PreToolUse": original}
        for name in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"):
            assert (tmp_path / name).as_posix() in data["claudeMdExcludes"]
            assert (child / name).as_posix() not in data["claudeMdExcludes"]
        return 0

    monkeypatch.setattr(Path, "open", watched)
    monkeypatch.setattr(worker, "run_all", inspect)
    monkeypatch.setattr(sys, "argv", worker_args(tmp_path, child) + ["--skills", "on"])
    assert worker.main() == 0
    assert not seen[0].exists() and settings.read_bytes() == before
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    home = tmp_path / "home" / ".claude"
    home.mkdir(parents=True)
    (home / "settings.json").write_bytes(before)
    assert worker.guard_hooks() == original


def valid_contract():
    return {
        "status": "complete",
        "answer": "ok",
        "evidence": [{"file": "a", "claim": "duplicate", "start_line": 1, "end_line": 2}],
        "proposed_edits": [
            {"file": "a", "start_line": 2, "end_line": 2, "replacement": "", "rationale": "delete duplicate"}
        ],
        "missing_context": [{"symbol_or_range": "var", "reason": "need definition"}],
        "uncertainties": ["value at runtime"],
    }


@pytest.mark.parametrize(
    "field,key,bad",
    [
        ("evidence", "claim", " "),
        ("evidence", "file", None),
        ("evidence", "start_line", True),
        ("evidence", "start_line", 0),
        ("evidence", "end_line", 2.0),
        ("proposed_edits", "end_line", 1),
        ("proposed_edits", "file", ""),
        ("proposed_edits", "replacement", None),
        ("proposed_edits", "rationale", " "),
        ("missing_context", "symbol_or_range", ""),
        ("missing_context", "reason", []),
        ("uncertainties", None, False),
        ("uncertainties", None, " "),
        ("evidence", None, "text"),
    ],
)
def test_nested_contract_items(field, key, bad):
    reply = valid_contract()
    assert not reader.check_contract(reply, "a", [])
    if key:
        reply[field][0][key] = bad
    else:
        reply[field][0] = bad
    assert any(field + "[0]" in error for error in reader.check_contract(reply, "a", []))


def events(*rows):
    return "\n".join(map(json.dumps, rows))


RESULT = {"type": "result", "subtype": "success", "result": "done", "modelUsage": {"claude-example-1": {}}}


@pytest.mark.parametrize("reason", ["max_tokens", "max_output_tokens", "model_context_window_exceeded"])
def test_incomplete_text_kept_but_failed(tmp_path, monkeypatch, reason):
    packet = tmp_path / "p.md"
    packet.write_text("input")
    output = tmp_path / "a.md"
    message = {
        "type": "assistant",
        "message": {
            "model": "claude-example-1",
            "stop_reason": reason,
            "content": [{"type": "text", "text": "partial"}],
        },
    }
    proc = subprocess.CompletedProcess([], 0, events(message, RESULT | {"result": "partial"}), "")
    monkeypatch.setattr(reader.bare, "run_tree", lambda *a, **k: proc)
    monkeypatch.setattr(worker, "run_tree", lambda *a, **k: proc)
    rows = [reader.run_one([], {}, "task", packet, output, 3), worker.run_one([], tmp_path, "task", 3)]
    assert output.read_text() == "partial" and rows[1]["report"] == "partial"
    for row in rows:
        assert not row["ok"] and row["stop"] == reason
        assert not row["cost_known"] and row["cost_usd"] is None
        assert row["model_ids"] == ["claude-example-1"]


@pytest.mark.parametrize(
    "denied,reverse,allowed",
    [
        (["a", "b"], False, False),
        (["b"], False, False),
        (["b"], True, False),
        (["a"], True, True),
        (["a"], False, True),
        ([], False, True),
    ],
)
def test_last_invocation_controls_recovery(tmp_path, monkeypatch, denied, reverse, allowed):
    calls = [{"type": "tool_use", "id": key, "name": "Read", "input": "private argument"} for key in "ab"]
    responses = [{"type": "tool_result", "tool_use_id": key, "is_error": key in denied} for key in "ab"]
    denials = [{"tool_use_id": key, "tool_name": "Read", "tool_input": "private argument"} for key in denied]
    data = events(
        {"type": "assistant", "message": {"content": calls, "model": "claude-other-1"}},
        {"type": "user", "message": {"content": responses[::-1] if reverse else responses}},
        RESULT | {"total_cost_usd": 0, "permission_denials": denials},
    )
    monkeypatch.setattr(worker, "run_tree", lambda *a, **k: subprocess.CompletedProcess([], 0, data, ""))
    row = worker.run_one([], tmp_path, "task", 3)
    assert row["ok"] is allowed
    assert row["tool_calls"] == 2 and len(row["permission_denials"]) == len(denied)
    assert row["recovered"] is (bool(denied) and allowed)
    assert row["last_tool_refused"] is ("b" in denied)
    assert row["model_ids"] == ["claude-other-1", "claude-example-1"] and row["cost_known"]
    assert "private argument" not in json.dumps(row) + (tmp_path / "result.json").read_text()


def test_refusal_without_confirmed_recovery_fails(tmp_path, monkeypatch):
    error = {"type": "tool_result", "tool_use_id": "a", "is_error": True,
             "content": "Claude requested permissions to use Read, but you haven't granted it yet."}
    for data in (
        events(RESULT | {"permission_denials": [{"tool_name": "Read"}]}),
        events({"type": "user", "message": {"content": [error]}}, RESULT),
        events(
            {
                "type": "user",
                "message": {"content": [error, dict(error, tool_use_id="b", content="other error")]},
            },
            RESULT,
        ),
    ):
        monkeypatch.setattr(worker, "run_tree", lambda *a, **k: subprocess.CompletedProcess([], 0, data, ""))
        row = worker.run_one([], tmp_path, "task", 3)
        assert not row["ok"] and not row["recovered"]


def test_doer_probe_and_partial_cost_reporting(tmp_path, monkeypatch, capsys):
    (tmp_path / "prompt").write_text("check")
    monkeypatch.setattr(sys, "argv", worker_args(tmp_path, tmp_path))
    monkeypatch.setattr(worker, "probe", lambda *a: {"input_tokens": 10, "cost_usd": 0.07})
    monkeypatch.setattr(
        worker, "run_tree", lambda *a, **k: subprocess.CompletedProcess([], 0, events(RESULT), "")
    )
    assert worker.main() == 0
    assert "including probe $0.070000, 1 unknown" in capsys.readouterr().err


def test_reported_models_and_unknown_probe_cost(tmp_path, monkeypatch):
    (tmp_path / "prompt").write_text("check")
    (tmp_path / "one.md").write_text("input")
    answer = {
        "type": "assistant",
        "message": {"model": "claude-example-1", "content": [{"type": "text", "text": "ok"}]},
    }

    counted = dict(RESULT, usage={"input_tokens": 100})      # a load check with no token count is an error now

    def process(cmd, **kwargs):
        assert cmd[0] == "fixture/claude.cmd"
        return subprocess.CompletedProcess(cmd, 0, events(answer, counted), "")

    monkeypatch.setattr(reader.bare, "run_tree", process)
    assert reader.main(reader_args(tmp_path)) == 0
    for name in ("results", "probes"):
        meta = json.loads((tmp_path / "answers" / (name + ".jsonl")).read_bytes())
        assert meta["model_ids"] == ["claude-example-1"]
        assert meta["cost_usd"] is None and not meta["cost_known"]


def test_no_result_retains_text_without_success(tmp_path, monkeypatch):
    (tmp_path / "one.md").write_text("input")
    answer = {"type": "assistant", "message": {"content": [{"type": "text", "text": "unfinished"}]}}
    proc = subprocess.CompletedProcess([], 0, events(answer), "")
    monkeypatch.setattr(reader.bare, "run_tree", lambda *a, **k: proc)
    monkeypatch.setattr(worker, "run_tree", lambda *a, **k: proc)
    output = tmp_path / "answer.md"
    shot = reader.run_one([], {}, "task", tmp_path / "one.md", output, 3)
    doer = worker.run_one([], tmp_path, "task", 3)
    assert not shot["ok"] and not doer["ok"]
    assert output.read_text() == "unfinished" and doer["report"] == "unfinished"
    assert not json.loads((tmp_path / "result.json").read_bytes())["cost_known"]
