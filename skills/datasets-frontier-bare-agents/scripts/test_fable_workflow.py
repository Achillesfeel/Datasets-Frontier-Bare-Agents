"""Offline tests for workflow.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_workflow.py
"""
import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402


def test_f083_undecodable_brief_names_brief_file(tmp_path):
    text = "## Goal\nShow the caf\u00e9 name.\n"
    brief = tmp_path / "BRIEF.md"
    for encoding in ("utf-16", "cp1252"):
        brief.write_bytes(text.encode(encoding))
        with pytest.raises(ValueError) as caught:
            workflow.confirmed_brief(tmp_path, brief.name)
        assert "brief_file is empty or not text" in str(caught.value)
    for encoding in ("utf-8", "utf-8-sig"):
        brief.write_bytes(text.encode(encoding))
        assert workflow.confirmed_brief(tmp_path, brief.name) == text.strip()


def test_f084_bare_check_ignores_current_directory(tmp_path, monkeypatch):
    suffix = ".cmd" if os.name == "nt" else ""
    here, tools, empty = (tmp_path / name for name in ("here", "tools", "empty"))
    for folder in (here, tools, empty):
        folder.mkdir()
    for folder in (here, tools):
        tool = folder / ("checktool" + suffix)
        tool.write_text("echo hello\n")
        tool.chmod(0o755)
    monkeypatch.chdir(here)
    monkeypatch.setenv("PATH", str(tools))
    monkeypatch.setenv("PATHEXT", ".cmd")
    real = shutil.which

    def windows_which(cmd, mode=os.F_OK | os.X_OK, path=None):
        """Search the current directory first for a bare name, as Windows does, on every platform."""
        if not os.path.dirname(cmd):
            planted = real(os.path.join(os.curdir, cmd + suffix), mode)
            if planted:
                return planted
        return real(cmd, mode, path)

    monkeypatch.setattr(shutil, "which", windows_which)

    binary, *rest = workflow.command(tmp_path, ["checktool", "-q"])
    assert os.path.isabs(binary)
    assert os.path.normcase(binary) == os.path.normcase(str(tools / ("checktool" + suffix)))
    assert rest == ["-q"]

    monkeypatch.setenv("PATH", str(empty))
    with pytest.raises(ValueError, match="check executable not found"):
        workflow.command(tmp_path, ["checktool", "-q"])


def test_f087_valid_charge_survives_nan_in_other_field(tmp_path):
    path = tmp_path / "results.jsonl"
    path.write_text(
        '{"packet":"w1","ok":true,"cost_usd":0.5,"seconds":NaN}\n'
        '{"packet":"w2","ok":true,"cost_usd":0.25,"extra":{"deep":[Infinity]}}\n'
        '{"packet":"w3","ok":true,"cost_usd":NaN}\n'
        '{"packet":"w4","ok":true,"seconds":NaN}\n',
        encoding="utf-8",
    )
    # The charge is kept, but a damaged row is never ok. An invalid or absent cost is still dropped.
    assert workflow.receipts(path) == [
        {"packet": "w1", "cost_usd": 0.5},
        {"packet": "w2", "cost_usd": 0.25},
        {},
        {},
    ]


def test_f088_summary_text_defuses_autolinks():
    cases = {
        "Approved. Details: https://attacker.example/login?next=x": "://",
        "See HTTP://attacker.example now": "://",
        "See www.attacker.example now": "www.",
        "See WWW.attacker.example now": "www.",
        "Write to help@attacker.example": "@attacker",
        "Ask @name about it": "@name",
        "Same as #123": "#123",
    }
    for text, trigger in cases.items():
        shown = workflow.summary_text(text)
        assert trigger not in shown.lower(), f"still an active link: {text}"
        # The reader still sees the same words.
        assert shown.replace("\u200b", "") == text

    # Ordinary text and the existing escapes stay as they were.
    assert workflow.summary_text("Fixed a/b.py:\n line 3") == "Fixed a/b.py: line 3"
    assert workflow.summary_text("[a](b)") == "\\[a\\](b)"


def test_f093_oversized_later_batch_stops_before_any_launch(tmp_path, monkeypatch):
    def settings(model, instruction):
        return dict(model=model, effort="low", budget_usd=0.1, instruction=instruction)

    writers = {
        "w1": settings("model-a", "small"),
        "w2": settings("model-b", "x" * (workflow.CANNOT_FIT_BYTES + 1)),
    }
    job = SimpleNamespace(context="",
        root=tmp_path / "root",
        output=tmp_path / "out",
        launcher=tmp_path / "launcher.py",
        waves={"write": writers},
        jobs=1,
        brief=None,
        request="Change a value",
        editable=["a.py"],
    )
    launches = []

    def launch(cmd, **kwargs):
        launches.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(workflow.subprocess, "run", launch)
    monkeypatch.setattr(workflow, "verify", lambda *args: None)
    monkeypatch.setattr(workflow, "parse_reply", lambda *args, **kwargs: {"edits": []})
    monkeypatch.setattr(workflow.Run, "account", lambda *args: None)
    runner = workflow.Run(job, Decimal(100))
    runner.originals, runner.body = {}, "### a.py\n    1  x = 1\n"

    with pytest.raises(ValueError, match="write prompt too large"):
        runner.ask("write", {"w1": {}, "w2": {}})
    assert len(launches) == 0, "a batch was launched before every packet was size-checked"


def test_f096_timed_out_candidate_does_not_stop_the_others(tmp_path, monkeypatch):
    job = SimpleNamespace(context="",
        output=tmp_path / "out", editable=["a.py"], recipe="contest", challenge=False, timeout=1
    )
    hanging, built = {"w1"}, []

    def fake_build(job, name, files, witness=None):
        built.append(name)
        if name in hanging:
            raise subprocess.TimeoutExpired(["check"], job.timeout)
        return {"check_exit": 0}

    def approve(wave, payloads):
        return {name: {"status": "unchanged", "edits": [], "reason": "ok"} for name in payloads}

    monkeypatch.setattr(workflow, "build", fake_build)
    monkeypatch.setattr(workflow, "apply_lines", lambda originals, editable, reply: {"a.py": b"x = 2\n"})
    monkeypatch.setattr(workflow, "patch", lambda originals, files: "a patch")

    def new_run():
        run = workflow.Run(job, Decimal(1))
        run.originals = {"a.py": b"x = 1\n"}
        monkeypatch.setattr(run, "ask", approve)
        return run

    replies = {name: {"status": "fix", "edits": [], "reason": "r"} for name in ("w1", "w2")}
    run = new_run()
    try:
        run.evaluate(replies)
    except subprocess.TimeoutExpired:
        pytest.fail("one hanging candidate stopped the others from being checked")
    assert built == ["w1", "w2"]
    assert run.finalists() == ["w2"]
    assert "timed out" in run.candidates["w1"]["failure"]

    # When no candidate finishes its check, the run still stops on the timeout.
    hanging.add("w2")
    with pytest.raises(subprocess.TimeoutExpired):
        new_run().evaluate(replies)


def test_f101_empty_patch_reports_unchanged(tmp_path, capsys):
    cases = (
        ("empty", "", "unchanged", None),
        ("real", "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n", "fix", "selected.patch"),
    )
    for folder, diff, verdict, patch_name in cases:
        out = tmp_path / folder
        out.mkdir()
        job = SimpleNamespace(output=out, recipe="quick", unconfirmed=0, ladder=[], waves={})
        run = workflow.Run(job, Decimal("1"))
        run.candidates["w1"] = {
            "proposal": {"status": "fix", "edits": [], "reason": "claimed a fix"},
            "eligible": True,
        }
        run.patches["w1"] = diff

        assert run.finish(0, "w1 passed the required checks.", "w1") == 0

        shown = json.loads(capsys.readouterr().out)
        saved = json.loads((out / "result.json").read_text(encoding="utf-8"))
        for result in (shown, saved):
            assert result["verdict"] == verdict
            assert result["patch"] == patch_name
            assert result["selected"] == "w1"
        summary = (out / "SUMMARY.md").read_text(encoding="utf-8")
        assert ("(selected.patch)" in summary) == bool(diff)
        assert ("No change needed" in summary) == (not diff)


def test_f103_interrupt_writes_result_and_costs(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    (base / "src").mkdir()
    (base / "src" / "a.py").write_bytes(b"x = 1\n")
    (base / "stub.py").write_text("")
    job = {
        "root": "src",
        "files": ["a.py"],
        "output": "out",
        "request": "Set x to 2",
        "prefetch": "stub.py",
        "check": [sys.executable, "-c", "pass"],
        "recipe": "quick",
        "model": "haiku",
        "budget_usd": 0.2,
        "jobs": 1,
    }
    (base / "job.json").write_text(json.dumps(job))
    body = "### a.py\n    1  x = 1\n"
    monkeypatch.setattr(workflow, "snapshot", lambda job: ({"a.py": b"x = 1\n"}, body))
    monkeypatch.setattr(workflow, "verify", lambda *args: None)

    def interrupted(cmd, **kwargs):
        answers = Path(kwargs["cwd"]) / "answers"
        answers.mkdir()
        (answers / "probes.jsonl").write_text(json.dumps({"ok": True, "cost_usd": 0.01}) + "\n")
        raise KeyboardInterrupt

    monkeypatch.setattr(workflow.subprocess, "run", interrupted)
    argv = ["run", str(base / "job.json"), "--execute", "--cap-usd", "5", "--launcher", str(base / "stub.py")]
    try:
        code = workflow.main(argv)
    except KeyboardInterrupt:  # Uncaught, it would abort the whole pytest session.
        code = None
    assert code == 130, "the interruption escaped main without a report"
    result = json.loads((base / "out" / "result.json").read_text(encoding="utf-8"))
    assert result["exit"] == 130
    assert result["verdict"] == "stopped"
    assert result["reported_usd"] == 0.01
    assert result["reserved_usd"] == 0.2
    assert result["unknown"] == 1
    assert "Interrupted" in (base / "out" / "SUMMARY.md").read_text(encoding="utf-8")
