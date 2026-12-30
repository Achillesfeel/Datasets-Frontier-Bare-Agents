"""Tests for workflow.py. Offline."""
import inspect
import json
import os
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import types
import unicodedata
import unittest
from decimal import Decimal
from pathlib import Path, PurePath
from types import SimpleNamespace

import pytest

import workflow
from flow_io import load, parse_reply

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


def test_only_a_check_that_never_started_stops_the_run(tmp_path, monkeypatch):
    log = tmp_path / "builds" / "baseline" / "check.log"
    log.parent.mkdir(parents=True)
    direct = ["python", "-I", "-B", "checks/check.py"]
    shell = ["powershell", "-Command", "python check.py"]
    tox = ["python", "-m", "tox"]

    def stopped(code, text, check):
        log.write_bytes(text.encode())
        monkeypatch.setattr(workflow, "build", lambda *args: {"check_exit": code})
        job = SimpleNamespace(check=check, ladder=[])
        run = SimpleNamespace(job=job, stages=[], originals={}, out=tmp_path)
        run.timed = lambda event, name, files: workflow.Run.timed(run, event, name, files)
        try:
            workflow.Run.check_untouched(run, "baseline")
        except workflow.Stop:
            return True
        return False

    missing = "can't open file 'check.py': [Errno 2] No such file or directory\n"
    child = "python: can't open file 'missing.py': [Errno 2] No such file or directory\n"
    cmd = "'nope' is not recognized as an internal or external command,\r\noperable program or batch file.\r\n"

    # The check ran and failed. It only mentioned or quoted such a message.
    for check in (direct, shell, tox):
        assert not stopped(1, "AssertionError: expected 'missing input', got \"can't open file 'x.txt'\"\n", check)
        assert not stopped(1, "can't open file 'data.txt'\n", check)
        assert not stopped(2, "mytool: can't open file 'data.txt'\n", check)
        assert not stopped(1, "AssertionError: expected 'x', got \"" + cmd.strip() + "\"\n", check)
        assert not stopped(1, "AssertionError: got \"" + child.strip() + "\"\n", check)
        assert not stopped(0, cmd, check)

    # The check ran and a child process of its own could not start.
    assert not stopped(1, cmd, direct)
    assert not stopped(2, child, direct)

    # The check never started, whatever exit code a wrapper passes on.
    assert stopped(2, "/usr/bin/python3: " + missing, direct)
    assert stopped(2, "C:\\Users\\O'Brien\\Python312\\python.exe: " + missing, direct)
    assert stopped(1, "C:\\Program Files\\Python312\\python.exe: " + missing, shell)
    assert stopped(1, "python : C:\\Python312\\python.exe: " + missing, shell)
    # `python -m tox` opens no script file of its own, so the message came from a check that ran.
    assert not stopped(1, "python3.12: " + missing + "tox: exit 2\n", tox)
    assert stopped(1, cmd, ["cmd", "/c", "nope"])
    assert stopped(1, cmd.replace("nope", '"C:\\my tools\\nope"'), ["cmd", "/c", "nope"])

    # Documented: the shell's own exit codes count without a message.
    assert all(stopped(code, "", direct) for code in (126, 127, 9009))


def test_body_lines_are_not_headings(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow, "snapshot", lambda job: ({}, ""))
    count = 0

    def warnings_for(goal="## Goal", hold="## Must hold", keep="## Keep"):
        nonlocal count
        count += 1
        text = f"{goal}\nIt works.\n\n{hold}\n- Adds numbers\n\n{keep}\n- Old names"
        monkeypatch.setattr(workflow.Run, "ask", lambda self, wave, payloads: {"draft": text})
        run = workflow.Run(SimpleNamespace(output=tmp_path / str(count), context=""), 1)
        assert run.draft()[0] == 0
        return run.warnings

    # Real headings stay accepted, with trailing text, punctuation or other markup.
    assert warnings_for() == []
    for goal in (
        "## Goal (what the user sees)",
        "## Goal.",
        "> ## Goal",
        "- **Goal**: it works",
        "**Goal:** it works",
        "**Goal** - it works",
        "**Goal (what the user sees)**",
        "**Goal**",
        "Goal:",
        "Goal\n====",
    ):
        assert warnings_for(goal=goal) == [], goal
    assert warnings_for(hold="## Must hold - behaviours") == []
    assert warnings_for(hold="**Must hold:**") == []
    assert warnings_for(keep="## Keep?") == []

    # A bullet or sentence that only starts with the word is not a heading.
    for keep in (
        "- Keep the old return value?",
        "* Keep the old return value?",
        "- Keep: the old return value?",
        "* Keep: the old return value?",
        "Keep: the old return value?",
        "- **Keep** the old return value?",
        "- **Keep the old return value?**",
    ):
        assert warnings_for(keep=keep) == ["missing headings: Keep"], keep
    for goal in ("Goal of this change is speed.", "Goal: speed of this change"):
        assert warnings_for(goal=goal) == ["missing headings: Goal"], goal


def test_oserror_reason_names_the_error(tmp_path, monkeypatch, capsys):
    secret = str(tmp_path / "private" / "a.txt")
    cases = [
        (shutil.Error([(secret, secret + ".bak", "copy failed")]), "Error (I/O)"),
        (shutil.SameFileError(f"{secret!r} and {secret!r} are the same file"), "SameFileError (I/O)"),
        (OSError(9, "Bad file descriptor", 7), "Bad file descriptor (I/O)"),
        (OSError(13, "Permission denied", os.fsencode(secret)), "Permission denied (a.txt)"),
        (FileNotFoundError(2, "No such file or directory", secret), "No such file or directory (a.txt)"),
    ]
    state = {}

    class FakeJob:
        recipe, unconfirmed, ladder, timeout = "quick", 0, [], 60

        def __init__(self, *args):
            self.output = tmp_path / f"out{state['i']}"

        def plan(self):
            return {"ceiling_usd": 0.1}

    def execute(self):
        raise cases[state["i"]][0]

    monkeypatch.setattr(workflow, "Job", FakeJob)
    monkeypatch.setattr(workflow.Run, "execute", execute)
    for i, (_, expected) in enumerate(cases):
        state["i"] = i
        code = workflow.main(["run", "job.json", "--execute", "--cap-usd", "1"])
        out, err = capsys.readouterr()
        reason = json.loads(out.strip().splitlines()[-1])["reason"]
        assert reason == expected, reason
        assert code == 4
        assert "private" not in reason
        folder = tmp_path / f"out{i}"
        assert (folder / "result.json").is_file() and (folder / "SUMMARY.md").is_file()
        if i < 2:
            assert "workflow:" in err
        if i == 0:
            assert "copy failed" in err


NOT_FOUND = b"AssertionError: Must hold 1\n'sometool' is not recognized as an internal or external command,\n"
CHILD = b"python.exe: can't open file '/job/helper.py': [Errno 2] No such file or directory\n"
OWN = b"python.exe: can't open file '/job/check.py': [Errno 2] No such file or directory\n"


def test_python_option_values_are_not_the_script(tmp_path):
    log = tmp_path / "check.log"
    launches = (
        ["python.exe", "-X", "utf8", "check.py"],
        ["python.exe", "-W", "error", "check.py"],
        ["python.exe", "-I", "-B", "-X", "utf8", "check.py"],
        ["python.exe", "-m", "pytest", "tests/test_x.py"],
    )
    for tail in (NOT_FOUND, CHILD):
        log.write_bytes(tail)
        for check in launches:
            # The check ran and failed with exit 1, so it is a normal failing baseline.
            assert not workflow.cannot_run(1, log, check), (tail, check)
    # Exit 2 is also what Python gives for a script it cannot open, so the exit code must not decide this one.
    log.write_bytes(CHILD)
    assert not workflow.cannot_run(2, log, ["python.exe", "-X", "utf8", "check.py"])
    # The interpreter's own failure to open its script still counts, whatever options come first.
    log.write_bytes(OWN)
    assert workflow.cannot_run(2, log, ["python.exe", "-X", "utf8", "check.py"])
    assert workflow.cannot_run(2, log, ["python.exe", "-I", "-B", "check.py"])


def test_refusal_names_real_path(tmp_path, monkeypatch):
    real = Path.resolve
    base = real(tmp_path)
    (base / "runneradmin" / "src").mkdir(parents=True)

    def resolve(self, *args, **kwargs):
        # Stand in for Windows expanding an 8.3 short name to its long name.
        return Path(str(real(self, *args, **kwargs)).replace("RUNNER~1", "runneradmin"))

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(ValueError) as caught:
        workflow.checked_directory(base, "RUNNER~1/src")
    message = str(caught.value)
    assert "root and output must not traverse links" in message
    assert "short names" in message, message
    assert str(base / "runneradmin" / "src") in message, message


GUESSES = ["Totals round up?", "**Negative input raises?**", "Output stays sorted\uff1f"]
GUESSED = "## Goal\n{}\n## Must hold\nZero stays zero.\n{}\n## Keep\n{}".format(*GUESSES)
SETTLED = "## Goal\nTotals round up.\n## Must hold\nZero stays zero.\n## Keep\nOutput stays sorted."


def make_job(base, brief, **extra):
    (base / "src").mkdir(parents=True)
    (base / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (base / "tool.py").write_text("", encoding="utf-8")
    (base / "BRIEF.md").write_text(brief, encoding="utf-8")
    cfg = dict(
        root="src",
        files=["a.py"],
        output="out",
        request="Fix the rounding",
        prefetch="tool.py",
        recipe="quick",
        model="haiku",
        budget_usd=0.1,
        jobs=1,
        brief_file="BRIEF.md",
    )
    (base / "job.json").write_text(json.dumps(cfg | extra), encoding="utf-8")
    return workflow.Job(base / "job.json", base / "tool.py", "check")


def test_unconfirmed_lines_not_called_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow.bare, "check_model", lambda *args: None)
    base = tmp_path.resolve()
    for form, extra in (("function", {}), ("script", {"check_form": "script"})):
        job = make_job(base / form, GUESSED, allow_unconfirmed_brief=True, **extra)
        assert (job.check_form, job.unconfirmed) == (form, 3)
        for role in ("read", "write", "repair", "review", "check"):
            text = workflow.prompt(job, role)
            assert "confirmed by the user" not in text, (form, role)
            assert "confirmed brief" not in text, (form, role)
            assert "every Must hold line" not in text, (form, role)
            assert "NOT confirmed" in text and "not requirements" in text
            assert json.dumps(GUESSES, ensure_ascii=False) in text
            assert GUESSED in text
        check = workflow.prompt(job, "check")
        assert "every confirmed Must hold line" in check
        assert "at least two confirmed Keep behaviours" in check
        settled = make_job(base / (form + "-settled"), SETTLED, **extra)
        text = workflow.prompt(settled, "check")
        assert settled.unconfirmed == 0
        assert "Targeted brief, confirmed by the user:" in text
        assert "confirmed brief" in text and "every Must hold line" in text
        assert "NOT confirmed" not in text


def test_damaged_evidence_line_is_a_miss_not_a_crash(tmp_path):
    opts = {"rung2": {"model": "m", "effort": "low", "budget_usd": 0.1, "instruction": "focus"}}
    folder = tmp_path / "repair2" / "1"
    (folder / "packets").mkdir(parents=True)
    (folder / "answers").mkdir()
    (folder / "steps.md").write_bytes(b"steps")
    (folder / "answers" / "probes.jsonl").write_bytes(b'{"ok": true, "cost_usd": 0.01}\n')
    (folder / "answers" / "results.jsonl").write_bytes(b'{"packet": "rung2.md", "ok": true, "cost_usd": 0.02}\n')
    (folder / "answers" / "rung2.answer.md").write_bytes(b"anything")
    packet = folder / "packets" / "rung2.md"

    prior = workflow.Prior.__new__(workflow.Prior)
    prior.path, prior.changed, prior.originals = tmp_path, None, {}
    prior.settings = {"repair2": dict(opts)}
    prior.job = types.SimpleNamespace(ladder=[(1, "write", "rung1"), (2, "repair2", "rung2")])

    # Intact evidence line: the batch is reusable and its evidence is returned parsed.
    packet.write_bytes(workflow.packet_text("focus", '{"a": 1}', "BODY\n").encode())
    record, why = prior.match("repair2", opts, "steps", "BODY\n", {}, None)
    assert why is None and record["shown"] == {"rung2": {"a": 1}}

    # Truncated evidence line, receipts intact: a plan (payloads=None) must report a miss, not raise.
    packet.write_bytes(workflow.packet_text("focus", '{"proposal": ', "BODY\n").encode())
    record, why = prior.match("repair2", opts, "steps", "BODY\n", {}, None)
    assert record is None
    assert why == "its earlier reply is damaged or cannot be used"


@pytest.mark.parametrize("interrupted", [False, True])
def test_only_completed_adoption_can_be_reused(tmp_path, monkeypatch, interrupted):
    opts = {"rung2": {"model": "m", "effort": "low", "instruction": "focus"}}
    earlier = tmp_path / "earlier" / "repair2" / "1"
    current = tmp_path / "current" / "repair2" / "1"
    workflow.put(earlier / "answers" / "probes.jsonl", '{"ok": true}\n')
    workflow.put(earlier / "answers" / "results.jsonl", '{"packet": "rung2.md", "ok": true}\n')
    workflow.put(earlier / "answers" / "rung2.answer.md", "synthetic reply")
    workflow.put(current / "steps.md", "steps")
    workflow.put(current / "packets" / "rung2.md", workflow.packet_text("focus", "{}", "BODY\n"))

    run = workflow.Run.__new__(workflow.Run)
    run.prior = SimpleNamespace(path=tmp_path / "earlier")
    run.reused = []
    event = dict(stage="repair2", batch=1, names=["rung2"], model="m")
    original = dict(folder=earlier, original_usd=Decimal("0.03"), original_unknown=0)
    if interrupted:
        copytree = workflow.shutil.copytree

        def copy_then_fail(source, destination):
            copytree(source, destination)
            raise OSError("synthetic interruption after answers were copied")

        monkeypatch.setattr(workflow.shutil, "copytree", copy_then_fail)
        with pytest.raises(OSError, match="synthetic interruption"):
            run.adopt(event, original, current)
        assert not run.reused and "reused" not in event
    else:
        run.adopt(event, original, current)
        assert event["reused"] and len(run.reused) == 1

    assert (current / "answers" / "rung2.answer.md").is_file()
    prior = workflow.Prior.__new__(workflow.Prior)
    prior.path, prior.changed, prior.originals = tmp_path / "current", None, {}
    prior.settings = {"repair2": opts}
    prior.job = SimpleNamespace(ladder=[(2, "repair2", "rung2")])
    match_args = ("repair2", opts, "steps", "BODY\n", {}, None)
    record, why = prior.match(*match_args)
    if interrupted:
        assert record is None
        assert why == "its earlier adoption did not finish"
    else:
        assert why is None and record["folder"] == current
        # An older finished copy has a receipt without an explicit adoption state.
        receipt = current / "reused.json"
        legacy = workflow.load(receipt)
        legacy.pop("state", None)
        workflow.dump(receipt, legacy)
        record, why = prior.match(*match_args)
        assert why is None and record["folder"] == current


def batch(folder, job, wave, name, payload, body, answer):
    files = {
        "steps.md": workflow.prompt(job, workflow.role_of(wave)),
        f"packets/{name}.md": workflow.packet_text("", workflow.canonical(payload), body),
        "answers/probes.jsonl": json.dumps({"ok": True, "cost_usd": 0.01}) + "\n",
        "answers/results.jsonl": json.dumps({"packet": name + ".md", "ok": True, "cost_usd": 0.02}) + "\n",
        f"answers/{name}.answer.md": json.dumps(answer),
    }
    for rel, text in files.items():
        path = folder / wave / "1" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())


def test_overruled_write_depends_on_checks(tmp_path):
    root, old = tmp_path / "root", tmp_path / "prior"
    root.mkdir()
    (root / "a.py").write_bytes(b"x = 1\n")
    opts = dict(model="m", effort="low", budget_usd=0.5, instruction="")
    waves = {
        "read": {"reader": opts},
        "write": {"w1": opts},
        "review": {"w1": opts},
        "repair": {"retry": opts},
        "recheck": {"retry": opts},
    }
    job = SimpleNamespace(recipe="review", context="", files=["a.py"], editable=["a.py"], root=root, waves=waves,
                          ladder=[], brief=None, request="make x two", check_form="function")
    body = "### a.py\n    1  x = 1\n"
    (old / "input" / "src").mkdir(parents=True)
    (old / "input" / "src" / "a.py").write_bytes(b"x = 1\n")
    (old / "input" / "packet.md").write_bytes(body.encode())
    (old / "plan.json").write_text(json.dumps({"recipe": "review", "stages": waves}))
    (old / "files.json").write_text(json.dumps(["a.py"]))
    batch(old, job, "read", "reader", {}, body, {"status": "unchanged", "edits": [], "reason": "already two"})
    # The earlier free check failed, so the writer was told the reader had been overruled.
    told = {"reader": "already two", "reader_verdict": workflow.OVERRULED.format("exited 1")}
    fix = {"status": "fix", "edits": [{"file": "a.py", "line": 1, "text": "x = 2"}], "reason": "set x"}
    batch(old, job, "write", "w1", told, body, fix)
    prior = workflow.Prior(old, job)
    plan = prior.adjust(dict(ceiling_usd=10.0, agents=5, probes=5, note=""))
    stages = {s["stage"]: s for s in plan["reuse"]["stages"]}
    assert set(stages) == {"read", "write"}, plan["reuse"]
    one = workflow.PROBE + Decimal("0.5")
    # The check runs again and may report another outcome, so this reuse must not be promised.
    assert stages["write"]["depends_on_checks"] is True
    assert ("write", "w1") not in prior.promised
    assert plan["ceiling_usd"] == float(Decimal("10.0") - one)
    assert plan["reuse"]["ceiling_if_checks_repeat_usd"] == float(Decimal("10.0") - 2 * one)


def test_challenge_size_checked_before_paid_calls(tmp_path, monkeypatch):
    raw = b"value = 12345\n" * 2000
    originals = {"a.py": raw}
    body = "### a.py\n" + "".join(f"{i:5}  {t}\n" for i, t in enumerate(raw.decode().splitlines(), 1))
    s = dict(model="m", effort="low", budget_usd=1.0, instruction="")
    job = SimpleNamespace(context="",
        output=tmp_path / "out",
        root=tmp_path,
        launcher=tmp_path / "launcher.py",
        ladder=[],
        challenge=True,
        witness=None,
        recipe="adversarial",
        request="fix it",
        brief=None,
        files=["a.py"],
        editable=["a.py"],
        jobs=1,
        check_form="script",
        waves={
            "read": {"reader": s},
            "write": {"w1": s},
            "review": {"w1": s},
            "challenge": {"w1": s},
            "adjudicate": {"w1": s},
        },
    )
    small = workflow.packet_text("", workflow.canonical({"reader": "x" * 50}), body)
    limit = 500 + max(
        len(workflow.build_prompt(workflow.prompt(job, role), small).encode()) for role in ("read", "write", "review")
    )
    monkeypatch.setattr(workflow, "CANNOT_FIT_BYTES", limit)
    monkeypatch.setattr(workflow, "snapshot", lambda job: (originals, body))
    monkeypatch.setattr(workflow, "verify", lambda *a, **k: None)
    paid = []

    def fake_run(cmd, **kwargs):
        paid.append(cmd)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(workflow.subprocess, "run", fake_run)
    run = workflow.Run(job, Decimal("100"))
    error = None
    try:
        run.execute()
    except Exception as exc:
        error = exc
    assert paid == [], "a paid wave was launched although the challenge prompt cannot fit"
    assert error is not None and "challenge prompt too large" in str(error)


def test_invalid_edits_keep_other_writers(monkeypatch, tmp_path):
    job = types.SimpleNamespace(context="",
        output=tmp_path / "out", editable=["a.py"], recipe="contest", timeout=60, challenge=False, ladder=[]
    )
    run = workflow.Run(job, Decimal("1"))
    run.originals = {"a.py": b"x = 1\n"}
    built, reviewed = [], []

    def fake_apply(originals, editable, reply):
        if any(edit["line"] > 1 for edit in reply["edits"]):
            raise ValueError("line 99 is past the end of a.py")
        return {"a.py": b"x = 2\n"}

    def fake_build(job, name, files, witness=None):
        built.append(name)
        return {"check_exit": 0}

    def fake_ask(wave, payloads, tolerate=False):
        reviewed.append((wave, sorted(payloads)))
        return {name: {"status": "unchanged", "edits": [], "reason": "ok"} for name in payloads}

    monkeypatch.setattr(workflow, "apply_lines", fake_apply)
    monkeypatch.setattr(workflow, "build", fake_build)
    monkeypatch.setattr(workflow, "patch", lambda originals, files: "-x = 1\n+x = 2\n")
    monkeypatch.setattr(run, "ask", fake_ask)
    bad = {"status": "fix", "edits": [{"file": "a.py", "line": 99, "text": "x = 2"}], "reason": "r"}
    good = {"status": "fix", "edits": [{"file": "a.py", "line": 1, "text": "x = 2"}], "reason": "r"}

    # w1 cannot be applied. w2 was paid for too, so it must still be built and reviewed.
    run.evaluate({"w1": bad, "w2": good})

    assert built == ["w2"]
    assert reviewed == [("review", ["w2"])]
    assert run.candidates["w1"]["failure"].startswith("invalid edits: ")
    assert not run.candidates["w1"]["eligible"]
    assert run.finalists() == ["w2"]

    # With nothing built, the invalid edits still stop the run as before.
    with pytest.raises(ValueError):
        run.evaluate({"w1": bad})


def test_rung_interrupted_during_check(tmp_path, monkeypatch):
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


def test_timed_out_check_is_not_interrupted(tmp_path, monkeypatch):
    def hang(job, name, files, **kwargs):
        if name == "r2":
            raise KeyboardInterrupt   # Ctrl+C while the check runs
        raise subprocess.TimeoutExpired(["check"], job.timeout)

    monkeypatch.setattr(workflow, "build", hang)
    monkeypatch.setattr(workflow, "apply_lines", lambda originals, editable, reply: dict(originals))
    monkeypatch.setattr(workflow, "patch", lambda originals, files: "")
    job = types.SimpleNamespace(
        output=tmp_path, timeout=7, editable=["a.py"], ladder=[], recipe="gated", unconfirmed=0, waves={}
    )
    run = workflow.Run(job, Decimal("1"))
    run.originals = {"a.py": b"x = 1\n"}
    reply = {"status": "fix", "edits": [], "reason": "try"}

    assert run.attempt("r1", reply) is False
    assert run.candidates["r1"]["failure"] == "check timed out after 7s"
    # A build cut off by Ctrl+C leaves an event with neither an exit nor a timeout.
    with pytest.raises(KeyboardInterrupt):
        run.attempt("r2", reply)

    assert run.finish(6, "ladder exhausted: no rung passed the check") == 6
    summary = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")
    assert "| Build | r1 | Timed out |" in summary
    assert "| Build | r2 | Interrupted |" in summary
    stages = workflow.load(tmp_path / "result.json")["stages"]
    assert stages[0] == {"stage": "build", "name": "r1", "timeout": 7}
    assert stages[1] == {"stage": "build", "name": "r2"}


class FakeJob:
    recipe = "quick"
    ladder = []
    unconfirmed = 0
    timeout = 60

    def __init__(self, path, launcher, drafting=None):
        self.output = path.parent / "out"

    def plan(self):
        return {"ceiling_usd": 0.1}


def test_report_write_failure_keeps_exit_code(tmp_path, monkeypatch, capsys):
    def execute(self):
        self.patches["w1"] = "--- a/x.py\n+++ b/x.py\n"
        return "w1"

    def full_disk(path, text):
        raise OSError(28, "No space left on device", str(path))

    monkeypatch.setattr(workflow, "Job", FakeJob)
    monkeypatch.setattr(workflow.Run, "execute", execute)
    monkeypatch.setattr(workflow, "put", full_disk)

    code = workflow.main(["run", str(tmp_path / "job.json"), "--execute", "--cap-usd", "1"])

    captured = capsys.readouterr()
    # A finished run must not be reported as an invalid job (exit 2).
    assert code == 0, f"exit {code}, stderr: {captured.err}"
    shown = json.loads(captured.out.strip().splitlines()[-1])
    assert shown["verdict"] == "fix"
    assert shown["selected"] == "w1"
    assert "reported_usd" in shown
    assert "No space left" in captured.err


def test_undecodable_brief_names_brief_file(tmp_path):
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


def test_bare_check_ignores_current_directory(tmp_path, monkeypatch):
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


def test_valid_charge_survives_nan_in_other_field(tmp_path):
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


def test_summary_text_defuses_autolinks():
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


def test_oversized_later_batch_stops_before_any_launch(tmp_path, monkeypatch):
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


def test_timed_out_candidate_does_not_stop_the_others(tmp_path, monkeypatch):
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


def test_patch_summary_keeps_deletion_and_publication_approvals(monkeypatch):
    files = {}
    monkeypatch.setattr(workflow, "dump", files.__setitem__)
    monkeypatch.setattr(workflow, "put", files.__setitem__)
    job = SimpleNamespace(output=Path("out"), recipe="quick", unconfirmed=0, ladder=[], waves={})
    run = workflow.Run(job, Decimal("1"))
    run.patches["w1"] = "proposed change"
    assert run.finish(0, "passed", "w1") == 0
    summary = files[job.output / "SUMMARY.md"]
    assert "Always ask when it deletes a file or touches client or private data." in summary
    assert "separate approval before sending or publishing" in summary


def test_empty_patch_reports_unchanged(tmp_path, capsys):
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


def test_interrupt_writes_result_and_costs(tmp_path, monkeypatch):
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


CHECK = '''def check(m):
    main = m["x052main"]
    assert m["json"].VALUE == 1, "the job's own json.py loads"
    assert main.TEXT == "[1]", "a neighbour gets the library json"
    assert main.NAME == "LATIN CAPITAL LETTER A", "a neighbour gets the library unicodedata"
    assert main.TEST is m["test"], "a neighbour gets the job's test.py"
    assert main.MOD is m["x052mod"], "a neighbour gets the same module by its short name"
'''


MAIN = '''import json
import test
import unicodedata
import x052mod
TEXT = json.dumps([1])
NAME = unicodedata.name("A")
TEST = test
MOD = x052mod
'''


# Python 3.9 has no sys.stdlib_module_names, so "old" removes it before the generated check runs.
RUNNER = '''import sys
if sys.argv[1] == "old":
    vars(sys).pop("stdlib_module_names", None)
exec(compile(open("CHECK.py", encoding="utf-8").read(), "CHECK.py", "exec"))
'''


def test_subfolder_check_runs_without_stdlib_module_names(tmp_path):
    package = tmp_path / "x052pkg"
    package.mkdir()
    names = ["json", "unicodedata", "test", "x052mod"]
    for name in names:
        (package / f"{name}.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "x052main.py").write_text(MAIN, encoding="utf-8")
    files = [f"x052pkg/{name}.py" for name in [*names, "x052main"]]
    script = workflow.LOADER.replace("@FILES@", ascii(files)) + CHECK + workflow.CALL
    (tmp_path / "CHECK.py").write_text(script, encoding="utf-8")
    for version in ("current", "old"):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", RUNNER, version],
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{version}: {proc.stderr}"


TEXT = '''def check(m):
    import sys
    sys.drafted_calls += 1
    assert m["drafted_work"].double(2) == 4, "double must still work"
'''


def test_spawn_child_does_not_rerun_check(tmp_path, monkeypatch):
    (tmp_path / "drafted_work.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
    # The draft is the file draft_check itself writes for the function form; only the paid call is replaced.
    job = SimpleNamespace(context="", output=tmp_path / "out", check_form="function", files=["drafted_work.py"])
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
    monkeypatch.setitem(sys.modules, "drafted_work", None)
    monkeypatch.setattr(sys, "drafted_calls", 0, raising=False)

    # Run as the user would: the check runs once and exits 0.
    with pytest.raises(SystemExit) as done:
        runpy.run_path(str(path), run_name="__main__")
    assert done.value.code == 0
    assert sys.drafted_calls == 1

    # A spawn-started multiprocessing child (macOS default) re-imports the main
    # script this way. It must only define things, not run the check and exit.
    try:
        runpy.run_path(str(path), run_name="__mp_main__")
    except SystemExit as error:
        pytest.fail(f"spawned child reran the check and exited {error.code}")
    assert sys.drafted_calls == 1, "the check ran again inside the simulated spawn child"


NOTE = (
    b"xcode-select: note: No developer tools were found, requesting install.\n"
    b"If developer tools are located at a non-default location on disk, use `sudo xcode-select --switch "
    b"path/to/Xcode.app` to specify the Xcode that you wish to use for command line developer tools, "
    b"and cancel the installation dialog.\nSee `man xcode-select` for more details.\n"
)


XCRUN = (
    b"xcrun: error: invalid active developer path (/Library/Developer/CommandLineTools), "
    b"missing xcrun at: /Library/Developer/CommandLineTools/usr/bin/xcrun\n"
)


TRACE = b"Traceback (most recent call last):\nAssertionError: total is wrong\n"


def test_macos_python_stub_cannot_run(tmp_path, monkeypatch):
    """The platform and the stub's output are simulated. No Mac is needed."""
    monkeypatch.setattr(workflow.sys, "platform", "darwin")
    log = tmp_path / "check.log"
    stub = ["/usr/bin/python3", "check.py"]
    others = (
        ["/opt/homebrew/bin/python3", "check.py"],
        ["/usr/local/bin/python3", "-m", "pytest"],
        ["/bin/bash", "run.sh"],
    )
    for text in (NOTE, XCRUN):
        log.write_bytes(text)
        assert workflow.cannot_run(1, log, stub), text
        assert workflow.cannot_run(1, log, ["/usr/bin/python3", "-m", "pytest"]), text
        assert not workflow.cannot_run(0, log, stub), text
        # Another program started, so a tool that it called was missing.
        for check in others:
            assert not workflow.cannot_run(1, log, check), (check, text)
        # The message beside other output came from a check that ran.
        for mixed in (text + TRACE, TRACE + text, b'expected "' + text):
            log.write_bytes(mixed)
            for check in (stub, *others):
                assert not workflow.cannot_run(1, log, check), (check, mixed)
    log.write_bytes(TRACE)
    assert not workflow.cannot_run(1, log, stub)
    # The same path on another system is a real Python.
    monkeypatch.setattr(workflow.sys, "platform", "linux")
    log.write_bytes(XCRUN)
    assert not workflow.cannot_run(1, log, stub)


def test_link_message_names_resolved_path(tmp_path, monkeypatch):
    # Simulate macOS, where /tmp is a link to /private/tmp, without needing a real symlink.
    link = os.path.abspath(tmp_path / "tmp")
    target = os.path.abspath(tmp_path / "private" / "tmp")

    def fake_resolve(self, strict=False):
        text = os.path.abspath(self)
        if text == link or text.startswith(link + os.sep):
            text = target + text[len(link):]
        return type(self)(text)

    monkeypatch.setattr(workflow.Path, "resolve", fake_resolve)

    # A path with no link in it is still accepted unchanged.
    plain = os.path.join(target, "bare-out")
    assert str(workflow.checked_directory(tmp_path, plain)) == plain

    # A path through the link is still refused, and the message now says what to write instead.
    with pytest.raises(Exception) as caught:
        workflow.checked_directory(tmp_path, os.path.join(link, "bare-out"))
    message = str(caught.value)
    assert "root and output must not traverse links" in message
    assert os.path.join(target, "bare-out") in message, message


def test_check_keeps_venv_symlink(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    target = base / "usr" / "python3.12"
    target.parent.mkdir()
    target.write_text("real interpreter")
    link = base / ".venv" / "bin" / "python"
    link.parent.mkdir(parents=True)
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError, AttributeError):
        # No symlink privilege here (Windows): simulate what resolve() does to a POSIX venv link.
        link.write_text("link stand-in")
        real = Path.resolve

        def fake(self, *args, **kwargs):
            if self.name == "python" and self.parent.name == "bin":
                return target
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", fake)
    # Take the execute bit and PATHEXT out of the picture: any existing file is runnable.
    monkeypatch.setattr(workflow.shutil, "which", lambda p, *a, **k: p if os.path.isfile(p) else None)

    argv = workflow.command(base, [".venv/bin/python", "-m", "pytest", "-q"])

    assert argv[1:] == ["-m", "pytest", "-q"]
    got = os.path.normcase(argv[0])
    assert got != os.path.normcase(str(target)), "the venv link was followed to the system interpreter"
    assert got == os.path.normcase(os.path.abspath(link))


def test_python_not_found_hints_python3(tmp_path, monkeypatch):
    # Simulate stock Ubuntu: PATH holds python3 only, and on_path tries no other names.
    def posix_on_path(exe):
        return "/usr/bin/python3" if exe == "python3" else None

    monkeypatch.setattr(workflow, "on_path", posix_on_path)
    for name in ("python", "python.exe", "py"):
        with pytest.raises(ValueError) as caught:
            workflow.command(tmp_path, [name, "check.py"])
        message = str(caught.value)
        assert message.startswith(f"check executable not found: {name}"), message
        assert "python3" in message, f"no hint that python3 is the name to use: {message}"
    # Other names get no hint, and a found name still resolves as before.
    with pytest.raises(ValueError) as caught:
        workflow.command(tmp_path, ["make", "test"])
    assert str(caught.value) == "check executable not found: make"
    assert workflow.command(tmp_path, ["python3", "check.py"]) == ["/usr/bin/python3", "check.py"]


def test_output_inside_root_by_other_case(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    (base / "Project").mkdir()
    (base / "Project" / "a.py").write_text("x = 1\n")
    if not (base / "project").exists():
        pytest.skip("needs a case-insensitive file system")
    (base / "prefetch.py").write_text("")
    (base / "launcher.py").write_text("")
    job = base / "job.json"
    job.write_text(
        json.dumps(
            {
                "root": "Project",
                "files": ["a.py"],
                "output": "project/out",
                "request": "change x",
                "prefetch": "prefetch.py",
                "check": [sys.executable, "-c", "pass"],
                "recipe": "quick",
                "model": "sonnet",
                "budget_usd": 0.5,
                "jobs": 1,
            }
        )
    )

    def case_sensitive(self, other):
        """What POSIX paths do: compare the parts as plain strings."""
        parts = Path(other).parts
        return self.parts[: len(parts)] == parts

    monkeypatch.setattr(PurePath, "is_relative_to", case_sensitive)
    with pytest.raises(ValueError, match="outside root"):
        workflow.Job(job, base / "launcher.py")
    assert not (base / "Project" / "out").exists()


def test_normalised_names_are_not_distinct(tmp_path):
    # APFS treats these two spellings as one file. The rule is on the strings, so it shows on any file system.
    composed, decomposed = "caf\u00e9.py", "cafe\u0301.py"
    assert composed != decomposed
    root = tmp_path / "root"
    root.mkdir()
    for name in (composed, decomposed):
        (root / name).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "prefetch.py").write_text("", encoding="utf-8")
    job = tmp_path / "job.json"
    job.write_text(
        json.dumps(
            {
                "root": "root",
                "files": [composed, decomposed],
                "output": "out",
                "request": "change x",
                "prefetch": "prefetch.py",
                "check": [sys.executable, "-c", "pass"],
                "recipe": "quick",
                "model": "sonnet",
                "budget_usd": 0.5,
                "jobs": 1,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expected distinct file names"):
        workflow.Job(job, None)


def test_listed_name_must_match_disk_spelling(tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    (root / "utils.py").write_text("X = 1\n")
    (root / "app.py").write_text("import utils\n")
    (tmp_path / "pack.py").write_text("")
    if not (root / "Utils.py").is_file():
        # Case-sensitive volume: answer is_file the way a case-insensitive one (macOS default) does.
        real = Path.is_file

        def is_file(self, *args, **kwargs):
            try:
                names = os.listdir(self.parent)
            except OSError:
                return False
            match = [n for n in names if n.lower() == self.name.lower()]
            return bool(match) and real(self.parent / match[0], *args, **kwargs)

        monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(workflow.bare, "check_model", lambda model: None)

    def job(label, files):
        cfg = dict(
            root="src",
            files=files,
            output="out-" + label,
            request="tidy",
            prefetch="pack.py",
            check=[sys.executable, "-c", "pass"],
            recipe="quick",
            model="m",
            budget_usd=0.1,
            jobs=1,
        )
        path = tmp_path / (label + ".json")
        path.write_text(json.dumps(cfg))
        return workflow.Job(path, None)

    # The file on disk is utils.py, so the listed spelling Utils.py must be refused.
    with pytest.raises(ValueError, match="invalid or missing relative file 'Utils.py'"):
        job("wrong", ["Utils.py", "app.py"])
    assert job("right", ["utils.py", "app.py"]).files == ["utils.py", "app.py"]


def test_composed_reply_matches_decomposed_file_name():
    listed = unicodedata.normalize("NFD", "caf\u00e9.py")
    composed = unicodedata.normalize("NFC", listed)
    assert listed != composed  # Same name to a reader, different strings.
    files = {listed: b"x = 1\nreturn x\n"}
    reply = dict(
        status="clear",
        input=1,
        expected=1,
        observed=1,
        file=composed,
        line=2,
        quote="return x",
        reason="traced the hardest case",
    )
    # Before the fix this raised ValueError("incomplete challenge evidence").
    assert workflow.evidence(reply, files) is True


def test_appledouble_packet_companion_ignored(tmp_path):
    opts = {"rung1": {"model": "m", "effort": "low", "budget_usd": 1, "instruction": ""}}
    steps, body = "the steps", "### a.py\n    1  x = 1\n"
    originals = {"a.py": b"x = 1\n"}
    folder = tmp_path / "out1" / "write" / "1"
    (folder / "packets").mkdir(parents=True)
    (folder / "answers").mkdir()
    (folder / "steps.md").write_bytes(steps.encode())
    (folder / "packets" / "rung1.md").write_bytes(workflow.packet_text("", "{}", body).encode())
    probe = {"ok": True, "cost_usd": 0.01}
    row = {"packet": "rung1.md", "ok": True, "cost_usd": 0.02}
    (folder / "answers" / "probes.jsonl").write_bytes(json.dumps(probe).encode() + b"\n")
    (folder / "answers" / "results.jsonl").write_bytes(json.dumps(row).encode() + b"\n")
    (folder / "answers" / "rung1.answer.md").write_bytes(b"{}")

    prior = workflow.Prior.__new__(workflow.Prior)
    prior.path = tmp_path / "out1"
    # A ladder job skips the reply parser, which keeps this test on match() alone.
    prior.job = SimpleNamespace(ladder=[(1, "write", "rung1")])
    prior.changed = None
    prior.originals = originals
    prior.body = body
    prior.settings = {"write": {"rung1": {"model": "m", "effort": "low"}}}

    record, why = prior.match("write", opts, steps, body, originals)
    assert record is not None, why  # The fixture itself is a finished batch.

    # What macOS leaves beside rung1.md on exFAT, FAT or SMB: a binary AppleDouble companion.
    companion = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \xff\xfe"
    (folder / "packets" / "._rung1.md").write_bytes(companion)

    record, why = prior.match("write", opts, steps, body, originals)
    assert record is not None, f"AppleDouble companion broke reuse: {why}"
    assert why is None
    assert record["folder"] == folder
    assert record["shown"] == {"rung1": {}}


def test_sigterm_sighup_reach_accounting(tmp_path, monkeypatch):
    # Simulate POSIX signal delivery: a fake handler table, and SIGHUP defined even on Windows.
    table, finished, state = {}, [], {}
    monkeypatch.setattr(signal, "SIGHUP", getattr(signal, "SIGHUP", 1), raising=False)
    monkeypatch.setattr(signal, "getsignal", lambda s: table.get(s, signal.SIG_DFL))
    monkeypatch.setattr(signal, "signal", lambda s, h: table.__setitem__(s, h))

    class FakeJob:
        timeout = 60

        def __init__(self, *args):
            self.output = state["out"]

        def plan(self):
            return {"ceiling_usd": 0.5}

    class FakeRun:
        def __init__(self, job, cap, prior):
            pass

        def execute(self):
            # The signal arrives during a paid batch. With the default action the process
            # would die here, and the accounting path would never run.
            handler = signal.getsignal(state["sent"])
            if callable(handler):
                handler(state["sent"], None)
            return "w1"

        def finish(self, code, reason, chosen=None, verdict=None):
            finished.append(code)
            return code

    monkeypatch.setattr(workflow, "Job", FakeJob)
    monkeypatch.setattr(workflow, "Run", FakeRun)

    def run(tag, sent):
        state.update(out=tmp_path / tag, sent=sent)
        argv = ["run", str(tmp_path / "job.json"), "--execute", "--cap-usd", "1"]
        return workflow.main(argv)

    for tag, sent in (("term", signal.SIGTERM), ("hup", signal.SIGHUP)):
        table.clear()
        assert run(tag, sent) == 130, f"{tag}: signal left at its default action, so the run dies unaccounted"
    assert finished == [130, 130]

    # A hangup that is already ignored, as under nohup, must stay ignored.
    table.clear()
    table[signal.SIGHUP] = signal.SIG_IGN
    assert run("nohup", signal.SIGHUP) == 0
    assert table[signal.SIGHUP] is signal.SIG_IGN


def test_listed_name_case_must_match_disk(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    (base / "src").mkdir()
    (base / "src" / "Helpers.py").write_text("X = 1\n")
    (base / "prefetch.py").write_text("")
    monkeypatch.setattr(workflow.bare, "check_model", lambda model: None)

    # Simulate a case-insensitive volume (the macOS default) wherever the test runs.
    real = Path.is_file

    def is_file(self, *args, **kwargs):
        if real(self, *args, **kwargs):
            return True
        try:
            entries = os.listdir(self.parent)
        except OSError:
            return False
        return any(e.casefold() == self.name.casefold() and real(self.parent / e) for e in entries)

    monkeypatch.setattr(Path, "is_file", is_file)

    def job(name, output):
        cfg = dict(
            root="src",
            files=[name],
            output=output,
            request="Make X two.",
            prefetch="prefetch.py",
            check=[sys.executable, "-c", "pass"],
            recipe="quick",
            model="any-model",
            effort=next(iter(workflow.bare.EFFORTS)),
            budget_usd=0.1,
            jobs=1,
        )
        path = base / (output + ".json")
        path.write_text(json.dumps(cfg))
        return workflow.Job(path, None)

    # The spelling that matches the disk is still accepted.
    assert job("Helpers.py", "out1").files == ["Helpers.py"]
    # A spelling that differs only in case is rejected at plan time, as on Linux.
    with pytest.raises(ValueError, match="invalid or missing relative file"):
        job("helpers.py", "out2")


@pytest.mark.parametrize("found, named, other", [
    (("python3",), "python3", "python"),            # stock Ubuntu or macOS: python3 but no python
    (("python",), "python", "python3"),             # stock Windows: python but no python3
    (("python", "python3"), "python", "python3"),   # both: python, as the summary always said
])
def test_summary_names_an_interpreter_that_is_on_path(tmp_path, monkeypatch, capsys, found, named, other):
    monkeypatch.setattr(workflow, "on_path", lambda exe: f"/usr/bin/{exe}" if exe in found else None)
    job = SimpleNamespace(output=tmp_path, recipe="check", unconfirmed=0, ladder=[])
    runner = workflow.Run(job, Decimal("1"))
    code = runner.finish(0, "Draft check written. It has not been run.", verdict="check_draft")
    capsys.readouterr()
    assert code == 0
    text = (tmp_path / "SUMMARY.md").read_text("utf-8")
    assert f'["{named}", "-I", "-B", "/absolute/path/CHECK.draft.py"]' in text, text
    assert f'["{other}", "-I"' not in text, "the example names the wrong interpreter"


def test_signal_kill_is_named_in_reports(tmp_path, monkeypatch):
    # Simulates POSIX, where a killed child has a negative return code. Windows also defines SIGSEGV.
    status = -int(signal.SIGSEGV)
    killed = f"{status} (killed by SIGSEGV)"
    monkeypatch.setattr(workflow, "build", lambda *args, **kwargs: {"check_exit": status})
    job = types.SimpleNamespace(
        output=tmp_path, recipe="gated", unconfirmed=0, timeout=60, check=["check"], witness=["witness"],
        editable=["a.py"], ladder=[(1, "write", "rung1")], waves={"write": {"rung1": {"model": "m"}}},
    )
    runner = workflow.Run(job, Decimal("5"))
    runner.originals = {"a.py": b"x = 1\n"}
    assert runner.already_met({}) is False
    assert runner.attempt("rung1", {"status": "unchanged", "edits": [], "reason": "r"}) is False
    runner.stages.append(dict(stage="build", name="plain", exit=1))
    runner.stages.append(dict(stage="build", name="odd", exit=-200))
    with pytest.raises(workflow.Stop) as launcher:
        runner.account("write", 1, ["rung1"], "m", Decimal("1"), status)
    runner.finish(launcher.value.code, str(launcher.value))
    text = (tmp_path / "SUMMARY.md").read_text(encoding="utf-8")

    assert f"| Build | rung1 | Exit {killed} |" in text
    assert f"write/1 launcher exit {killed}. See launch.log" in text
    assert f"| 1 | m | Failed: check exit {killed} |" in text
    assert f"The reader said no change is needed. The check exited {killed} on the untouched files" in text
    assert f"The check exited {killed} on the untouched files before any paid call." in text
    # Ordinary exits, and negative codes that are no signal, keep their wording.
    assert "| Build | plain | Exit 1 |" in text
    assert "| Build | odd | Exit -200 |" in text
    # Text that --reuse compares byte for byte is unchanged.
    assert runner.candidates["rung1"]["failure"] == f"check exit {status}"
    assert runner.brief["reader_verdict"] == f"unchanged, but the check exited {status} on the untouched files"

    reply = dict(status="clear", input=1, expected=1, observed=1, file="a.py", line=1, quote="x = 1", reason="r")
    runner.copies["w1"] = runner.originals
    runner.candidates["w1"] = {"proposal": {}, "eligible": False}
    monkeypatch.setattr(runner, "ask", lambda wave, data: {"w1": reply})
    with pytest.raises(workflow.Stop) as witness:
        runner.challenge(["w1"], False)
    assert str(witness.value) == f"witness blocked w1, exit {killed}"

    monkeypatch.setattr(workflow, "cannot_run", lambda *args: True)
    with pytest.raises(workflow.Stop) as blocked:
        runner.check_untouched("baseline")
    assert f"(exit {killed})" in str(blocked.value)


BUDGET = 0.5
WHOLE_BATCH = workflow.PROBE + 2 * Decimal(str(BUDGET))


def make_run(tmp_path, monkeypatch, unreadable, launch):
    settings = dict(model="sonnet", effort="low", budget_usd=BUDGET, instruction="")
    job = SimpleNamespace(
        output=tmp_path / "out",
        root=tmp_path,
        launcher=tmp_path / "never_started.py",
        waves={"write": {"w1": dict(settings), "w2": dict(settings)}},
        jobs=2,
        recipe="quick",
        request="Change a",
        editable=["a.py"],
        brief=None,
        unconfirmed=0,
        ladder=[],
    )
    run = workflow.Run(job, Decimal(100))
    run.originals, run.body = {}, "1: a"
    real = workflow.receipts

    def receipts(path):
        if path.name == unreadable:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    monkeypatch.setattr(workflow, "receipts", receipts)
    monkeypatch.setattr(workflow, "verify", lambda *args: None)
    monkeypatch.setattr(workflow.subprocess, "run", launch)
    return run


def assert_reserved_once(run):
    assert [call["name"] for call in run.calls] == ["probe", "w1", "w2"]
    assert all(call["cost_usd"] is None and call["missing"] for call in run.calls)
    assert run.reserved == WHOLE_BATCH
    assert run.spent == 0


@pytest.mark.parametrize("unreadable", ["probes.jsonl", "results.jsonl"])
@pytest.mark.parametrize("code", [0, 4])
def test_finished_batch_with_unreadable_receipts_is_reserved(tmp_path, monkeypatch, unreadable, code):
    def finished(*args, **kwargs):
        return SimpleNamespace(returncode=code)

    run = make_run(tmp_path, monkeypatch, unreadable, finished)
    with pytest.raises(PermissionError):
        run.ask("write", {"w1": {}, "w2": {}})
    assert_reserved_once(run)

    assert run.finish(4, "Permission denied") == 4
    result = json.loads((run.out / "result.json").read_text("utf-8"))
    assert result["unknown"] == 3
    assert result["reserved_usd"] == float(WHOLE_BATCH)
    assert len(result["calls"]) == 3
    assert "3 unknown costs" in (run.out / "SUMMARY.md").read_text("utf-8")


@pytest.mark.parametrize("unreadable", ["probes.jsonl", "results.jsonl"])
def test_interrupt_reserves_once_and_stays_an_interrupt(tmp_path, monkeypatch, unreadable):
    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    run = make_run(tmp_path, monkeypatch, unreadable, interrupted)
    with pytest.raises(KeyboardInterrupt):
        run.ask("write", {"w1": {}, "w2": {}})
    assert_reserved_once(run)


def make_run_notes(tmp_path, waves):
    output = tmp_path / "out"
    output.mkdir()
    job = SimpleNamespace(context="",
        output=output,
        root=tmp_path,
        launcher=tmp_path / "never_started.py",
        jobs=1,
        waves=waves,
        brief=None,
        unconfirmed=0,
        request="Change it",
        editable=["a.py"],
        check_form="function",
        recipe="review",
        ladder=[],
        challenge=False,
    )
    run = workflow.Run(job, workflow.PROBE + Decimal(10))
    run.originals, run.body = {}, ""
    return run


def test_help_mentions_drafts(capsys):
    with pytest.raises(SystemExit) as stopped:
        workflow.main(["--help"])
    assert stopped.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "Produces a proposed patch only" not in text
    assert "Writes a draft or a proposed patch" in text


def test_only_the_reader_is_not_asked_for_a_brief_reason(tmp_path):
    job = make_run_notes(tmp_path, {}).job
    text = workflow.prompt(job, "read")
    assert "brief reason" not in text
    assert '"reason":"requirements and risks, or the missing evidence"' in text
    for role in ("write", "review", "repair", "contest"):
        assert "brief reason" in workflow.prompt(job, role)


def test_interrupt_survives_unreadable_receipts(tmp_path, monkeypatch):
    settings = {"model": "stub", "effort": "low", "budget_usd": 0.5, "instruction": ""}
    run = make_run_notes(tmp_path, {"write": {"w1": settings}})

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt

    def unreadable(path):
        raise PermissionError(13, "in use", str(path))

    monkeypatch.setattr(workflow, "verify", lambda *args: None)
    monkeypatch.setattr(workflow, "receipts", unreadable)
    monkeypatch.setattr(workflow.subprocess, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run.ask("write", {"w1": {}})
    assert run.spent == 0
    assert run.reserved == workflow.PROBE + Decimal("0.5")
    assert [call["name"] for call in run.calls] == ["probe", "w1"]
    assert all(call["cost_usd"] is None and call["missing"] for call in run.calls)


def test_reader_note_is_corrected_when_a_repair_runs(tmp_path):
    run = make_run_notes(tmp_path, {"review": {"w1": {}}})
    asked = []

    def reject(passing):
        run.candidates["reader"]["review"] = {"status": "fix", "reason": "not met"}

    def ask(wave, payloads):
        asked.append(wave)
        return {}

    run.check_untouched = lambda name: {"check_exit": 0}
    run.review = reject
    run.ask = ask
    run.evaluate = lambda replies, retry=False: None
    assert run.already_met({"status": "unchanged", "edits": [], "reason": "met"})
    assert "no writer was called" in run.reader_note
    run.repair()
    assert asked == ["repair"]
    assert "no writer was called" not in run.reader_note
    assert run.reader_note.endswith("It did not hold, so a repair was needed.")


@pytest.mark.parametrize(
    "ending, expected",
    [
        ("", "0 lines end with a question mark."),
        (
            "?",
            "1 line ends with a question mark. "
            "Each must be corrected or confirmed before the brief can be used.",
        ),
    ],
)
def test_draft_message_matches_the_number_of_guesses(tmp_path, monkeypatch, ending, expected):
    run = make_run_notes(tmp_path, {})
    monkeypatch.setattr(workflow, "snapshot", lambda job: ({}, ""))
    text = "## Goal\nIt works\n## Must hold\nIt adds\n## Keep\nThe name" + ending
    run.ask = lambda wave, payloads: {"draft": text}
    code, reason, verdict = run.draft()
    assert (code, verdict) == (0, "draft")
    assert reason == "Draft written. Nothing else ran. " + expected


@pytest.mark.parametrize("mark", ["?", "\uff1f", "\u061f", "\u037e", "\u203d", "?!", "?."])
def test_every_question_mark_marks_a_guess(mark):
    text = f"## Goal\nDone.\n## Must hold\nRefunds are charged the fee{mark}\n## Keep\nTotals.\n"
    assert workflow.guess_lines(text) == [f"Refunds are charged the fee{mark}"]


@pytest.mark.parametrize("log", [
    b"check.sh: line 2: python: command not found\n",       # bash, macOS and Linux
    b"check.sh: 2: python: not found\n",                     # dash, Ubuntu's sh
    b"zsh:1: command not found: python\n",
])
def test_a_posix_shell_that_found_no_command_stops_the_run(log, tmp_path):
    path = tmp_path / "check.log"
    path.write_bytes(log)
    assert workflow.cannot_run(1, path, ["bash", "check.sh"])
    assert not workflow.cannot_run(0, path, ["bash", "check.sh"])
    assert not workflow.cannot_run(1, path, ["python", "check.py"])     # Python was started: a child's message is a result
    path.write_bytes(b"AssertionError: expected 'x: command not found'\n")
    assert not workflow.cannot_run(1, path, ["bash", "check.sh"])


def make_job_modules(tmp_path, monkeypatch, files, **extra):
    root = tmp_path / "src"
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "pack.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(workflow.bare, "check_model", lambda model: None)
    cfg = dict(
        root="src",
        files=files,
        output="out",
        request="tidy",
        prefetch="pack.py",
        check=[sys.executable, "-c", "pass"],
        recipe="quick",
        model="m",
        budget_usd=0.1,
        jobs=1,
    )
    path = tmp_path / "job.json"
    path.write_text(json.dumps(cfg | extra), encoding="utf-8")
    return workflow.Job(path, None)


def test_generated_check_loads_files_under_dotted_folders(tmp_path):
    files = [".github/scripts/c306a.py", "v1.2/c306b.py", "c306pkg/c306c.py"]
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).write_text("VALUE = 1\n", encoding="utf-8")
    check = (
        "def check(m):\n"
        '    assert m["c306a"].VALUE == 1 and m["c306b"].VALUE == 1, "both dotted folders load"\n'
        '    import c306pkg.c306c\n'
        '    assert m["c306c"] is c306pkg.c306c, "a real package still loads under its parent"\n'
    )
    script = workflow.LOADER.replace("@FILES@", ascii(files)) + check + workflow.CALL
    (tmp_path / "CHECK.py").write_text(script, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "CHECK.py"],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr


def test_function_form_refuses_two_files_with_one_module_name(tmp_path, monkeypatch):
    # Guard only: the job is refused before the loader could key two files alike.
    with pytest.raises(ValueError, match="cannot tell apart two files with the same module name"):
        make_job_modules(tmp_path, monkeypatch, ["a/utils.py", "b/utils.py"], check_form="function")


@pytest.mark.parametrize(
    "tail",
    [
        b"Traceback (most recent call last):\nValueError: WITNESS: MATCH\n",
        b"NOT A WITNESS: MATCH\n",
        b"WITNESS:\nMATCH\n",
    ],
)
def test_only_a_whole_last_line_is_a_witness_match(tmp_path, tail):
    log = tmp_path / "check.log"
    log.write_bytes(tail)
    assert workflow.witnessed(1, log) == "no match line"


def test_a_real_match_line_still_counts(tmp_path):
    log = tmp_path / "check.log"
    for tail in (b"WITNESS: MATCH", b"tracing\r\nWITNESS: MATCH\r\n", b"x\n  WITNESS: MATCH  \n\n"):
        log.write_bytes(tail)
        assert workflow.witnessed(1, log) == 1
    assert workflow.witnessed(0, log) == 0


def test_longer_closing_fence_and_trailing_space_are_stripped():
    body = "def check(m):\n    assert m"
    assert workflow.unfence("```python\n" + body + "\n````") == (body, True)
    assert workflow.unfence("~~~\n" + body + "\n~~~~~") == (body, True)
    assert workflow.unfence("```python\n" + body + "\n```\n") == (body, True)
    assert workflow.unfence("```python\n" + body + "\n``` \n\n") == (body, True)
    # A closing fence shorter than the opening one closes nothing.
    short = "````\n" + body + "\n```"
    assert workflow.unfence(short) == (short, False)
    assert workflow.unfence(body) == (body, False)


def test_integer_too_large_for_a_float_is_refused_as_an_amount():
    with pytest.raises(ValueError, match="expected a positive USD amount"):
        workflow.money(10**400)
    assert workflow.money(3) == 3


def test_guess_lines_end_only_at_lf():
    for sep in ("\u2028", "\u2029", "\x85", "\x0c", "\r"):
        text = f"Is the limit 50?{sep}Yes, confirmed by ops\nKeep the old name?\n"
        assert workflow.guess_lines(text) == ["Keep the old name?"], repr(sep)
    assert workflow.guess_lines("a\nb?\r\nc") == ["b?"]


def test_wave_planning_is_its_own_method(tmp_path, monkeypatch):
    # Structural: the constructor validates keys, _plan_waves builds the waves.
    assert "params[" not in inspect.getsource(workflow.Job.__init__)
    assert "params[" in inspect.getsource(workflow.Job._plan_waves)
    job = make_job_modules(tmp_path, monkeypatch, ["a.py"], recipe="contest", adversarial=True)
    assert list(job.waves) == [
        "read",
        "write",
        "review",
        "challenge",
        "adjudicate",
        "repair",
        "recheck",
        "rechallenge",
        "readjudicate",
        "contest",
    ]
    assert list(job.waves["write"]) == ["w1", "w2"] and job.ladder == [] and job.challenge is True


def test_check_timeout_over_one_day_is_refused_before_any_spend(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="check_timeout needs positive integer seconds, at most 86400"):
        make_job_modules(tmp_path, monkeypatch, ["a.py"], check_timeout=9999999)


def test_one_day_is_still_allowed(tmp_path, monkeypatch):
    assert make_job_modules(tmp_path, monkeypatch, ["a.py"], check_timeout=86400).timeout == 86400


def test_prompt_spells_editable_paths_as_the_files_are_named():
    job = SimpleNamespace(request="tidy", brief=None, unconfirmed=0, editable=["donn\u00e9es.py"])
    text = workflow.prompt(job, "write")
    assert 'Editable paths: ["donn\u00e9es.py"]' in text
    assert "\\u00e9" not in text


def reply_citing(line, quote):
    return dict(
        status="clear", input=1, expected=1, observed=1, file="a.py", line=line, quote=quote, reason="traced"
    )


@pytest.mark.parametrize("sep", ["\x0c", "\x0b", "\r", "\x1c", "\x85", "\u2028", "\u2029"])
def test_citation_lines_are_counted_at_lf_only(sep):
    files = {"a.py": f"# page{sep}break\r\ntotal = 1\r\nreturn total\n".encode()}
    assert workflow.evidence(reply_citing(3, "return total"), files) is True
    with pytest.raises(ValueError, match="challenge citation does not match"):
        workflow.evidence(reply_citing(4, "return total"), files)


def test_challenge_packet_numbers_lines_as_the_citation_check_does(tmp_path):
    copies = {"w1": {"a.py": b"\xef\xbb\xbf# page\x0cbreak\r\ntotal = 1\r\n\r\nreturn total\n"}}
    sent = {}

    def ask(wave, data):
        sent[wave] = data
        return {}

    run = SimpleNamespace(copies=copies, ask=ask, candidates={}, job=SimpleNamespace(witness=None))
    workflow.Run.challenge(run, ["w1"], False)
    lines = sent["challenge"]["w1"]["proposed_files"]["a.py"]
    # CRLF leaves no CR behind, and the last LF opens no extra line.
    assert lines == ["# page\x0cbreak", "total = 1", "", "return total"]
    assert workflow.evidence(reply_citing(lines.index("return total") + 1, "return total"), copies["w1"]) is True
    # --reuse rebuilds the files from the stored packet and must number them alike.
    rebuilt = {"a.py": "\n".join(lines).encode()}
    assert workflow.evidence(reply_citing(4, "return total"), rebuilt) is True


PY = [sys.executable, "-I", "-B"]


PACK = r"""
import hashlib, json, sys
from pathlib import Path
def flag(k):
    return Path(sys.argv[sys.argv.index(k) + 1])
out, src = flag("--out"), flag("--root")
(out / "src").mkdir(parents=True)
body, hashes = "", {}
for name in json.loads(flag("--files").read_text()):
    raw = (src / name).read_bytes()
    (out / "src" / name).parent.mkdir(parents=True, exist_ok=True)
    (out / "src" / name).write_bytes(raw)
    hashes[name] = hashlib.sha256(raw).hexdigest()
    body += "### " + name + "\n"
    body += "".join(f"{i:5}  {t}\n" for i,t in enumerate(raw.decode().splitlines(), 1))
(out / "packet.md").write_bytes(body.encode())
(out / "manifest.json").write_text(json.dumps(dict(files=hashes,bytes=len(body.encode()),
    packet_sha256=hashlib.sha256(body.encode()).hexdigest())))
"""


STUB = r"""
import json, sys
from pathlib import Path
def flag(k):
    return sys.argv[sys.argv.index(k)+1]
fixture = json.loads(Path(__file__).with_name("replies.json").read_text())
Path(__file__).with_name("launched").touch()
stage = Path.cwd().parent.name
out = Path(flag("--out-dir"))
out.mkdir()
packets = sorted(Path(flag("--packets-dir")).glob("*.md"))
assert float(flag("--cap-usd"))+1e-8 >= .05+len(packets)*float(flag("--budget-usd"))
assert Path(flag("--prompt-file")).is_file()
if fixture.get("limit") == stage:
    (out / "probes.jsonl").write_text(json.dumps({"ok":False,"cost_usd":None}))
    sys.exit(11)
(out / "probes.jsonl").write_text(json.dumps({"ok":True,"cost_usd":0.002,"input_tokens":50}))
for p in packets:
    reply = fixture[stage + "/" + p.stem]
    body = reply if isinstance(reply, str) else json.dumps(reply)
    (out / (p.stem+".answer.md")).write_bytes(body.encode())
    if fixture.get("missing") == stage:
        continue
    with (out/"results.jsonl").open("a") as f:
        f.write(json.dumps(dict(packet=str(p), ok=True, cost_usd=fixture.get("cost",0.01),
                                input_tokens=100, output_tokens=20)) + "\n")
"""


JOB_CHECK = """
from pathlib import Path
p = Path('answer.txt')
assert not Path('scratch').exists()
Path('scratch').write_text('new')
print('check example')
raise SystemExit(0 if p.read_text().splitlines()[0] in ('ok','okay') else 1)
"""


WITNESS = """
import json, sys
from pathlib import Path
w = json.load(sys.stdin)
if w['input'] != [1,2]:
    sys.exit(2)
if Path('answer.txt').read_text().startswith('okay'):
    sys.exit(0)
print('WITNESS: MATCH')
sys.exit(1)
"""


APPROVE = {"status": "unchanged", "edits": [], "reason": "approved independently"}
DRAFT = "## Goal\nThe label reads ok.\n\n## Must hold\n- Only line 1 changes?\n\n## Keep\n- The last line."
CONFIRMED = DRAFT.replace("?", ".")


SCRIPT = """from pathlib import Path
Path("RAN").write_text("the draft must never run")
assert Path("answer.txt").read_text().startswith("ok"), "label reads ok"
"""


FUNCTION = """def check(m):
    assert m["price-list"].total([1, 2]) == 3, "Must hold: the total adds up"
    assert m["tax"].rate() == 2, "Keep: the rate stays"
"""


FIRST = b"bad\r\nlast"


def write(text):
    return {
        "status": "fix",
        "edits": [{"file": "answer.txt", "line": 1, "text": text}],
        "reason": "private writer",
    }


def trace(status, quote="ok"):
    return {
        "status": status,
        "input": [1, 2],
        "expected": 3,
        "observed": 3 if status in ("clear", "rebut") else 4,
        "file": "answer.txt",
        "line": 1,
        "quote": quote,
        "reason": "1 + 2 is 3. Inspect the mapped label.",
    }


class Workflow(unittest.TestCase):
    def setUp(self):
        # System temp: a read-only install still runs, and a killed run leaves nothing beside the shipped scripts.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()  # workflow.py compares resolved paths, and TEMP can be an 8.3 name.
        self.out = self.base / "out"
        self.src = self.base / "src"
        self.src.mkdir()
        (self.src / "answer.txt").write_bytes(FIRST)
        (self.src / "locked.txt").write_bytes(b"read only")
        for name, text in {"pack": PACK, "stub": STUB, "check": JOB_CHECK, "witness": WITNESS}.items():
            (self.base / f"{name}.py").write_text(text)
        self.job = {
            "root": "src",
            "files": ["answer.txt", "locked.txt"],
            "editable": ["answer.txt"],
            "output": "out",
            "request": "Fix the first label",
            "recipe": "review",
            "prefetch": "pack.py",
            "check": PY + [str(self.base / "check.py")],
            "model": "haiku",
            "budget_usd": 0.1,
            "jobs": 2,
        }
        self.answers = {
            "read/reader": APPROVE,
            "write/w1": write("ok"),
            "write/w2": write("okay"),
            "review/w1": APPROVE,
            "review/w2": APPROVE,
            "contest/judge": {"choice": "A", "reason": "simpler"},
            "repair/retry": write("ok"),
            "recheck/retry": APPROVE,
            "challenge/w1": trace("clear"),
            "challenge/w2": trace("clear", "okay"),
            "rechallenge/retry": trace("clear"),
            "adjudicate/w1": trace("sustain"),
            "write/rung1": write("ok"),
            "repair2/rung2": write("ok"),
            "repair3/rung3": write("ok"),
        }

    def cli(self, *args, code=0):
        (self.base / "job.json").write_text(json.dumps(self.job))
        (self.base / "replies.json").write_text(json.dumps(self.answers))
        proc = subprocess.run(
            [*PY, SCRIPTS / "workflow.py", *args, "job.json", "--launcher", "stub.py"],
            cwd=self.base,
            capture_output=True,
            text=True,
            check=False,
        )
        self.stderr = proc.stderr
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        self.assertEqual((self.src / "answer.txt").read_bytes(), FIRST)
        return json.loads(proc.stdout) if proc.stdout else {}

    def execute(self, code=0):
        self.cli("run", "--execute", "--cap-usd", "5", code=code)
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["exit"], code)
        self.assertEqual((self.out / "selected.patch").exists(), result["verdict"] == "fix")
        self.assertTrue((self.out / "SUMMARY.md").is_file())
        return result

    def test_no_implicit_spend(self):
        self.job.update(recipe="contest", writers=[{}, {"model": "sonnet", "budget_usd": 0.25}])
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (8, 7, 1.3))
        self.cli("run", "--cap-usd", "5", code=2)
        self.cli("run", "--execute", "--cap-usd", "1.29", code=3)
        self.assertFalse(self.out.exists())

    def test_invalid_config_before_launch(self):
        (self.base / "x").write_text("outside")  # It exists, so only the path rule can refuse it.
        clean = self.job
        for args, rule in (
            ({"files": ["answer.txt", "locked.txt", "../x"]}, "invalid or missing relative file '../x'"),
            ({"output": "src/result"}, "fresh output directory outside root"),
            ({"check": "echo hi"}, "checks must be trusted argv lists"),
            ({"apply": True}, "unknown job keys ['apply']"),
            ({"jobs": False}, "invalid jobs count"),
            ({"budget_usd": -0.1}, "expected a positive USD amount"),
            ({"recipe": "contest", "writers": [{}]}, "contest needs 2 to 10 writers"),
        ):
            with self.subTest(args=args):
                self.job = {**clean, **args}  # Built per case: a red case must not leave its fault for the next.
                # Exit 2 is also a run without --execute, so each path must name its own rule.
                for command in (("plan",), ("run", "--execute", "--cap-usd", "5")):
                    self.cli(*command, code=2)
                    self.assertIn(rule, self.stderr, command)
        self.assertFalse((self.base / "launched").exists())
        self.assertFalse(self.out.exists())

    def test_quick_patch_and_retry_preserves_old_output(self):
        self.job.update(recipe="quick")
        edits = self.answers["write/w1"]["edits"]
        edits.append({"file": "answer.txt", "line": 2, "text": "end"})
        edits[0]["text"] = "ok\ninside"
        result = self.execute()
        self.assertEqual(
            (result["input_tokens"], result["output_tokens"], result["reported_usd"]), (150, 20, 0.012)
        )
        self.assertEqual((self.out / "builds/final/src/answer.txt").read_bytes(), b"ok\r\ninside\r\nend")
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("US$0.012000", summary)
        self.assertIn("only when the user asked for the change to be made", summary)
        self.assertIn("separate approval before sending or publishing", summary)
        before = (self.out / "selected.patch").read_bytes()
        self.assertIn(b"+end\n\\ No newline at end of file", before)
        self.cli("run", "--execute", "--cap-usd", "5", code=2)
        self.assertEqual((self.out / "selected.patch").read_bytes(), before)

    def test_failed_build_skips_review_and_repairs_once(self):
        self.answers["write/w1"] = APPROVE
        result = self.execute()
        self.assertEqual(result["selected"], "retry")
        self.assertFalse((self.out / "review").exists())
        self.assertTrue((self.out / "recheck").is_dir())
        self.assertNotIn("check example", (self.out / "repair/1/packets/retry.md").read_text())

    def test_review_rejection_requires_second_review(self):
        self.answers["review/w1"] = self.answers["recheck/retry"] = dict(APPROVE, status="fix")
        self.assertEqual(len(self.execute(6)["candidates"]), 2)

    def test_final_recheck_fails_closed(self):
        (self.base / "check.py").write_text(
            "from pathlib import Path\nassert Path.cwd().parent.name != 'final'"
        )
        self.answers["read/reader"] = dict(APPROVE, status="fix")  # Reach a writer: only a patch has a final check.
        self.execute(6)

    def test_reported_overrun_blocks_next_wave(self):
        self.answers.update(cost=5)
        result = self.execute(3)
        self.assertEqual(result["reported_usd"], 5.002)
        self.assertFalse((self.out / "write").exists())

    def test_invalid_cost_stops_as_missing(self):
        self.answers.update(cost="unknown")
        result = self.execute(4)
        self.assertEqual(result["reserved_usd"], 0.1)
        self.assertFalse((self.out / "write").exists())

    def test_verified_unchanged_has_no_patch(self):
        self.answers["read/reader"] = dict(APPROVE, status="fix")  # The writer, not the reader, finds it met.
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["write/w1"] = APPROVE
        self.assertEqual(self.execute()["verdict"], "unchanged")

    def test_no_change_cannot_pass_failed_check(self):
        self.job["recipe"] = "quick"
        self.answers["write/w1"] = APPROVE
        self.execute(6)

    def test_unknown_cost_reserved(self):
        self.answers.update(cost=None)
        result = self.execute()
        self.assertEqual((result["unknown"], result["reserved_usd"]), (3, 0.3))

    def test_missing_receipt(self):
        self.answers.update(missing="read")
        result = self.execute(4)
        self.assertEqual(result["unknown"], 1)
        self.assertFalse((self.out / "write").exists())

    def test_usage_limit(self):
        self.answers.update(limit="read")
        result = self.execute(11)
        self.assertEqual(result["reserved_usd"], 0.05)
        self.assertFalse((self.out / "write").exists())

    def test_bad_edits(self):
        # Exit 4 is also a missing receipt, so each case names its rule. A job cannot list "../outside" as
        # editable, so the allowlist is the only guard an edit's path meets.
        for i, (edit, rule) in enumerate((
            ({"line": True}, "invalid or duplicate line"),
            ({"file": "locked.txt"}, "edit outside editable paths"),
            ({"line": 3}, "line outside answer.txt"),
            ({"text": "bad"}, "a fix must change at least one line"),
            ({"file": "../outside"}, "edit outside editable paths"),
        )):
            with self.subTest(edit=edit):
                self.job.update(recipe="quick", output=f"bad{i}")
                self.out = self.base / self.job["output"]
                answer = self.answers["write/w1"] = write("ok")
                answer["edits"][0].update(edit)
                self.assertEqual(self.execute(4)["reason"], rule)
                self.assertFalse((self.out / "builds").exists())

    def test_contest_blind_and_exact(self):
        self.job.update(recipe="contest")
        result = self.execute()
        self.assertEqual(len(result["calls"]), 10)
        body = (self.out / "contest/1/packets/judge.md").read_text()
        self.assertNotIn("private writer", body)
        self.assertNotIn("approved independently", body)
        self.assertNotIn("haiku", body)
        data = json.loads(body.splitlines()[3])
        self.assertEqual(data["A"].encode(), (self.out / "selected.patch").read_bytes())

    def test_only_one_passing_skips_judge(self):
        self.job.update(recipe="contest")
        self.answers["write/w2"] = write("fails")
        result = self.execute()
        self.assertEqual(result["selected"], "w1")
        self.assertFalse((self.out / "contest").exists())
        self.assertFalse((self.out / "review/1/packets/w2.md").exists())

    def test_mixed_model_contest_with_challenges(self):
        self.job.update(
            recipe="contest", adversarial=True, writers=[{}, {"model": "sonnet", "effort": "high"}]
        )
        self.witness()
        self.job["recipe"] = "contest"
        self.answers["challenge/w2"] = trace("challenge", "okay")
        result = self.execute()
        self.assertEqual(result["selected"], "w1")
        self.assertEqual(result["candidates"]["w2"]["witness_exit"], 0)
        self.assertTrue((self.out / "write/2/answers/w2.answer.md").exists())
        self.assertFalse((self.out / "repair").exists())
        self.assertFalse((self.out / "contest").exists())

    def test_disputed_input_cannot_change(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["adjudicate/w1"] = dict(trace("rebut"), input=[2, 3])
        self.execute(4)

    def test_adversarial_true_challenge(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["write/w1"] = write("okay")
        for stage in ("challenge/w1", "adjudicate/w1"):  # The proposed line reads "okay", and a quote is the whole line.
            self.answers[stage] = dict(self.answers[stage], quote="okay")
        result = self.execute()
        self.assertEqual(result["selected"], "retry")
        self.assertIn("rechallenge", [s["stage"] for s in result["stages"]])
        body = (self.out / "challenge/1/packets/w1.md").read_text()
        self.assertNotIn("approved independently", body)
        self.assertNotIn("private writer", body)

    def test_adversarial_false_challenge(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["adjudicate/w1"] = trace("rebut")
        self.assertEqual(self.execute()["selected"], "w1")
        self.assertFalse((self.out / "repair").exists())

    def test_complete_fences_all_roles_and_false_objection(self):
        self.job.update(recipe="contest", adversarial=True)
        dispute = dict(trace("challenge"), reason='The line says "ok", but the input might fail.')
        self.answers["challenge/w1"] = dispute
        self.answers["adjudicate/w1"] = trace("rebut")
        for i, (key, obj) in enumerate(self.answers.items()):
            label = ("json", "", "JSON")[i % 3]
            self.answers[key] = f"  ```{label}\r\n{json.dumps(obj, indent=2)}\r\n```\r\n"
        result = self.execute()
        stages = {s["stage"] for s in result["stages"] if s.get("fenced_replies")}
        self.assertEqual(stages, {"read", "write", "review", "challenge", "adjudicate", "contest"})
        self.assertEqual(result["candidates"]["w1"]["challenge"], dispute)
        self.assertTrue(result["candidates"]["w1"]["eligible"])
        self.assertEqual(result["candidates"]["w1"]["adjudicate"]["status"], "rebut")
        raw = self.out / "challenge/1/answers/w1.answer.md"
        self.assertEqual(raw.read_bytes(), self.answers["challenge/w1"].encode())
        self.assertIn("Markdown fence", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_fences_do_not_relax_json(self):
        path = self.base / "answer.md"
        good = json.dumps(APPROVE)
        wrapped = "```json\n" + good + "\n```"
        path.write_text(good)
        self.assertEqual(parse_reply(path), APPROVE)
        path.write_text(wrapped)
        with self.assertRaises(ValueError):
            load(path)
        for text in (
            wrapped.replace("json", "python"),
            wrapped.replace("json", "jsonc"),
            wrapped[:-1],
            "```json\n" + good[:-1] + "\n```",
            "before\n" + wrapped,
            wrapped + "\nafter",
            wrapped + "\n" + wrapped,
            wrapped + good,
            good + good,
            "```\n" + good + good + "\n```",
            "```\n[]\n```",
            wrapped.replace("```", "~~~"),
            "```json " + good + " ```",
            wrapped.replace(good, '{"status":"fix",' + good[1:]),
            *(
                wrapped.replace('"edits": []', '"edits": [' + n + "]")
                for n in ("NaN", "Infinity", "-Infinity", "1e999")
            ),
        ):
            with self.subTest(raw=text), self.assertRaises(ValueError):
                path.write_text(text)
                parse_reply(path)

    def test_receipts_still_reject_fences(self):
        script = STUB + r"""
ledger = out / "results.jsonl"
ledger.write_text("```json\n" + ledger.read_text() + "```\n")
"""
        (self.base / "stub.py").write_text(script)
        result = self.execute(4)
        self.assertIn("missing or failed receipt", result["reason"])
        self.assertEqual(result["stages"][1]["exit"], 0)
        self.assertFalse((self.out / "write").exists())

    def test_fence_does_not_excuse_a_false_citation(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = "```json\n" + json.dumps(trace("challenge", "absent")) + "\n```"
        self.assertEqual(self.execute(4)["reason"], "challenge citation does not match")
        self.assertFalse((self.out / "adjudicate").exists())

    def test_bad_evidence(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("clear", "does not exist")
        # Exit 4 is any stop, so the reason must be the citation.
        self.assertEqual(self.execute(4)["reason"], "challenge citation does not match")
        self.assertFalse((self.out / "adjudicate").exists())

    def test_insufficient_evidence(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = {"status": "insufficient", "reason": "missing sample"}
        self.assertEqual(self.execute(6)["reason"], "insufficient evidence: missing sample")

    def witness(self):
        self.job.update(recipe="adversarial", witness_check=[*PY, str(self.base / "witness.py")])

    def test_local_witness_blocks_incorrect_clear(self):
        self.witness()
        self.answers["write/w1"] = write("okay")
        for stage in ("challenge/w1", "adjudicate/w1"):  # The proposed line reads "okay", and a quote is the whole line.
            self.answers[stage] = dict(self.answers[stage], quote="okay")
        self.assertEqual(self.execute(6)["reason"], "witness blocked w1, exit 0")

    def test_local_witness_disproves_objection(self):
        self.witness()
        self.assertEqual(self.cli("plan")["agents"], 7)
        self.answers["challenge/w1"] = trace("challenge")
        result = self.execute()
        self.assertEqual(result["candidates"]["w1"]["witness_exit"], 1)
        self.assertFalse((self.out / "adjudicate").exists())

    def test_local_witness_supports_objection(self):
        self.witness()
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["write/w1"] = write("okay")
        for stage in ("challenge/w1", "adjudicate/w1"):  # The proposed line reads "okay", and a quote is the whole line.
            self.answers[stage] = dict(self.answers[stage], quote="okay")
        result = self.execute()
        self.assertEqual(result["candidates"]["w1"]["witness_exit"], 0)
        self.assertEqual(result["selected"], "retry")

    def test_local_witness_invalid_input(self):
        self.witness()
        self.answers["challenge/w1"]["input"] = []
        self.assertEqual(self.execute(6)["reason"], "witness blocked w1, exit 2")

    def packet(self, stage, name):
        """The untrusted evidence a worker received."""
        return json.loads((self.out / stage / "1/packets" / f"{name}.md").read_text().splitlines()[3])

    def test_reader_brief_reaches_every_reviewer(self):
        """Reviewers once judged without the reader's criteria."""
        self.answers["read/reader"] = dict(APPROVE, status="fix", reason="line 1 must read ok")
        self.answers["review/w1"] = dict(APPROVE, status="fix", reason="blocked")
        for recipe in ("review", "adversarial"):
            with self.subTest(recipe=recipe):
                self.job.update(recipe=recipe, output=recipe)
                self.out = self.base / recipe
                result = self.execute()
                self.assertEqual(self.packet("write", "w1"), {"reader": "line 1 must read ok"})
                for stage, name in (("review", "w1"), ("recheck", "retry")):
                    body = self.packet(stage, name)
                    self.assertEqual(body.get("brief"), {"reader": "line 1 must read ok"})
                    self.assertNotIn("private writer", json.dumps(body))
                self.assertNotIn("baseline", [s["stage"] for s in result["stages"]])

    def test_reader_unchanged_with_passing_check_skips_the_writer(self):
        """A reader that said no change is needed once still paid for a writer."""
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["read/reader"] = dict(APPROVE, reason="already met")
        for recipe, stages in (("review", ["read", "review"]), ("adversarial", ["read", "review", "challenge"])):
            with self.subTest(recipe=recipe):
                self.job.update(recipe=recipe, output=recipe)
                self.out = self.base / recipe
                self.answers["challenge/reader"] = trace("clear", "bad")
                self.answers["review/reader"] = APPROVE
                result = self.execute()
                self.assertFalse((self.out / "write").exists())
                self.assertEqual((result["verdict"], result["selected"]), ("unchanged", "reader"))
                self.assertEqual([c["stage"] for c in result["calls"]], [s for s in stages for _ in range(2)])
                body = self.packet("review", "reader")
                self.assertEqual((body["proposal"], body["brief"]["reader"]), ("(unchanged)", "already met"))
                self.assertIn("no writer was called", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_rejected_reader_unchanged_uses_the_one_repair(self):
        """A reader that is wrong about a weak check cannot end the run by itself."""
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["review/reader"] = dict(APPROVE, status="fix", reason="line 1 is still bad")
        result = self.execute()
        self.assertEqual((result["verdict"], result["selected"]), ("fix", "retry"))
        self.assertFalse((self.out / "write").exists())
        self.assertIn("line 1 is still bad", (self.out / "repair/1/packets/retry.md").read_text())
        self.assertLessEqual(len(result["calls"]), self.cli_plan_calls())

    def cli_plan_calls(self):
        plan = json.loads((self.out / "plan.json").read_text())
        return plan["agents"] + plan["probes"]

    def test_reader_unchanged_with_failing_check_is_overruled(self):
        result = self.execute()
        self.assertEqual((result["verdict"], result["selected"]), ("fix", "w1"))
        self.assertEqual([s.get("exit") for s in result["stages"] if s["stage"] == "baseline"], [1])
        self.assertNotIn("reader", result["candidates"])
        for stage in ("write", "review"):
            body = self.packet(stage, "w1")
            self.assertIn("exited 1 on the untouched files", json.dumps(body))
        self.assertIn("overruled", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_reader_unchanged_with_hanging_check_still_gets_a_writer(self):
        self.job["check_timeout"] = 5
        (self.base / "slow.py").write_text(
            "import time\nfrom pathlib import Path\n"
            "if Path('answer.txt').read_text().startswith('bad'):\n    time.sleep(30)\n"
        )
        self.job["check"] = PY + [str(self.base / "slow.py")]
        self.assertEqual(self.execute()["selected"], "w1")
        self.assertIn("timed out on the untouched files", json.dumps(self.packet("write", "w1")))

    def test_reader_unchanged_with_a_check_that_cannot_run_stops_before_a_writer(self):
        """A check that never started says nothing about the reader."""
        (self.base / "broken.exe").write_bytes(b"\x00not a program")
        (self.base / "broken.exe").chmod(0o755)
        for i, (recipe, check) in enumerate((
            ("review", PY + ["no_such_check.py"]),
            ("adversarial", PY + ["no_such_check.py"]),
            ("review", [str(self.base / "broken.exe")]),
        )):
            with self.subTest(recipe=recipe, check=check):
                self.job.update(recipe=recipe, check=check, output=f"cannot{i}")
                self.out = self.base / f"cannot{i}"
                result = self.execute(4)
                self.assertEqual({c["stage"] for c in result["calls"]}, {"read"})
                self.assertFalse((self.out / "write").exists())
                self.assertIn("the check cannot run on the untouched files", result["reason"])
                self.assertNotIn("overruled", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_summary_claims_no_stage_that_a_limit_stopped(self):
        self.answers["limit"] = "write"
        self.execute(11)
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        # The whole sentence: a phrase the tool never prints cannot be shown absent.
        self.assertIn(
            "\nThe reader said no change is needed. The check exited 1 on the untouched files, "
            "so that verdict was overruled and a writer was needed.\n",
            summary,
        )
        self.assertIn("| Write | w1 | Exit 11 |", summary)
        self.job.update(check=PY + ["-c", "pass"], output="passing")
        self.out = self.base / "passing"
        self.answers["limit"] = "review"
        self.execute(11)
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn(
            "\nThe reader said no change is needed. The check exited 0 on the untouched files, "
            "so no writer was called and that verdict needed a review.\n",
            summary,
        )
        self.assertIn("| Review | reader | Exit 11 |", summary)

    def test_contest_writers_run_whatever_the_reader_says(self):
        self.job.update(recipe="contest", check=PY + ["-c", "pass"])
        result = self.execute()
        self.assertEqual(set(result["candidates"]), {"w1", "w2"})
        self.assertEqual(self.packet("review", "w2")["brief"], {"reader": APPROVE["reason"]})

    def test_review_can_drop_the_reader(self):
        self.assertEqual((self.cli("plan")["agents"], self.cli("plan")["probes"]), (5, 5))
        self.job["stages"] = {"read": False}
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"]), (4, 4))
        self.assertNotIn("read", plan["stages"])
        result = self.execute()
        self.assertEqual((result["selected"], len(result["calls"])), ("w1", 4))
        self.assertFalse((self.out / "read").exists())
        self.assertNotIn("brief", self.packet("review", "w1"))
        for extra in ({"recipe": "adversarial"}, {"recipe": "contest"}, {"stages": {"read": 0}}, {"stages": {"review": False}}):
            with self.subTest(extra=extra):
                old = self.job.copy()
                self.job.update(extra, output="other")
                self.cli("plan", code=2)
                self.job = old

    def gated(self, **extra):
        self.job.update(recipe="gated", ladder=["haiku", "sonnet", "opus"], **extra)

    def rungs(self, result):
        return [(r["rung"], r["model"], r["outcome"]) for r in result["ladder"]]

    def test_gated_plan_shows_every_rung(self):
        self.gated()
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (3, 3, 0.45))
        self.assertEqual([r["model"] for r in plan["ladder"]], ["haiku", "sonnet", "opus"])
        self.assertEqual([r["ceiling_usd"] for r in plan["ladder"]], [0.15, 0.15, 0.15])
        self.assertFalse(plan["share_check_output"])
        self.assertFalse(plan["stop_if_baseline_passes"])
        self.job["share_check_output"] = True
        self.assertTrue(self.cli("plan")["share_check_output"])
        for args in (
            {"ladder": []},
            {"ladder": ["gpt"]},
            {"ladder": "haiku"},
            {"ladder": [{"temperature": 1}]},
            {"stages": {"review": {}}},
            {"stop_if_baseline_passes": "yes"},
            {"recipe": "quick"},
            {"recipe": "review", "ladder": None, "stop_if_baseline_passes": True},
        ):
            old = json.loads(json.dumps(self.job))
            self.job.update(args)
            self.job = {k: v for k, v in self.job.items() if v is not None}
            self.cli("plan", code=2)
            self.job = old
        self.assertFalse(self.out.exists())

    def test_gated_first_rung_passes_without_review(self):
        self.gated()
        result = self.execute()
        self.assertEqual((result["selected"], result["passed_rung"], result["baseline_exit"]), ("rung1", 1, 1))
        stages = [s["stage"] for s in result["stages"]]
        self.assertLess(stages.index("baseline"), stages.index("write"))
        self.assertEqual(self.rungs(result), [(1, "haiku", "passed"), (2, "sonnet", "not run"), (3, "opus", "not run")])
        self.assertEqual(result["ladder"][0]["reported_usd"], 0.012)
        self.assertEqual(len(result["calls"]), 2)
        for folder in ("read", "review", "recheck", "repair2", "repair3"):
            self.assertFalse((self.out / folder).exists(), folder)
        self.assertTrue((self.out / "builds/baseline/check.log").is_file())
        self.assertIn("Rung 1 (haiku) passed", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_gated_failed_check_climbs_with_check_output(self):
        self.gated(share_check_output=True)
        self.answers["write/rung1"] = write("fails")
        self.answers["repair2/rung2"] = write("okay")
        result = self.execute()
        self.assertEqual((result["selected"], result["passed_rung"]), ("rung2", 2))
        self.assertEqual(self.rungs(result), [(1, "haiku", "failed"), (2, "sonnet", "passed"), (3, "opus", "not run")])
        self.assertEqual([r["reported_usd"] for r in result["ladder"]], [0.012, 0.012, 0])
        packet = (self.out / "repair2/1/packets/rung2.md").read_text()
        self.assertIn("check example", packet)
        self.assertIn('"text": "fails"', packet)
        self.assertIn("Fix the first label", (self.out / "repair2/1/steps.md").read_text())
        launch = [s for s in result["stages"] if s["stage"] == "repair2"][0]
        self.assertEqual(launch["model"], "sonnet")
        self.assertFalse((self.out / "repair3").exists())

    def test_gated_malformed_rungs_fail_and_exhaustion_stops(self):
        self.gated()
        self.answers["write/rung1"] = "not json"
        self.answers["repair2/rung2"] = dict(write("ok"), edits=[{"file": "answer.txt", "line": 9, "text": "ok"}])
        self.answers["repair3/rung3"] = APPROVE  # Unchanged still fails the check on the originals.
        result = self.execute(6)
        self.assertEqual(result["verdict"], "stopped")
        self.assertIsNone(result["passed_rung"])
        self.assertEqual([r["outcome"] for r in result["ladder"]], ["failed"] * 3)
        self.assertIn("malformed", result["ladder"][0]["failure"])
        self.assertIn("line outside", result["ladder"][1]["failure"])
        self.assertIn("check exit 1", result["ladder"][2]["failure"])
        self.assertIn("ladder exhausted", result["reason"])
        self.assertIn("malformed", (self.out / "repair2/1/packets/rung2.md").read_text())

    def test_gated_check_timeout_fails_the_rung(self):
        self.gated(check_timeout=5)  # Every check gets this limit, and a busy PC can take over 1 s to start Python.
        (self.base / "slow.py").write_text(
            "import time\nfrom pathlib import Path\n"
            "first = Path('answer.txt').read_text().splitlines()[0]\n"
            "if first == 'slow':\n    time.sleep(30)\nraise SystemExit(first != 'ok')\n"
        )
        self.job["check"] = PY + [str(self.base / "slow.py")]
        self.answers["write/rung1"] = write("slow")
        result = self.execute()
        self.assertEqual(result["passed_rung"], 2)
        self.assertIn("timed out", result["ladder"][0]["failure"])

    def test_gated_launch_fault_stops_instead_of_climbing(self):
        self.gated()
        self.answers.update(missing="write")
        result = self.execute(4)
        self.assertFalse((self.out / "repair2").exists())
        self.assertEqual(result["ladder"][0]["reserved_usd"], 0.1)

    def test_gated_baseline_pass_can_stop_for_free(self):
        self.gated(stop_if_baseline_passes=True)
        self.job["check"] = PY + ["-c", "pass"]
        result = self.execute()
        self.assertEqual((result["verdict"], result["baseline_exit"], result["calls"]), ("already_passes", 0, []))
        self.assertEqual(result["reported_usd"], 0)
        self.assertFalse((self.out / "write").exists())
        self.assertIn("# Already passes", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_gated_baseline_pass_flags_unchanged(self):
        self.gated()
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["write/rung1"] = APPROVE
        result = self.execute()
        self.assertEqual((result["verdict"], result["baseline_exit"]), ("unchanged", 0))
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("already passed on the untouched files", summary)

    def test_gated_keeps_the_check_log_private_unless_asked(self):
        self.gated()
        self.answers["write/rung1"] = write("fails")
        self.answers["repair2/rung2"] = write("okay")
        result = self.execute()
        self.assertEqual(result["passed_rung"], 2)
        packet = (self.out / "repair2/1/packets/rung2.md").read_text()
        self.assertNotIn("check example", packet)
        self.assertIn('"text": "fails"', packet)

    def test_gated_check_that_cannot_run_stops_before_any_paid_call(self):
        self.gated()
        self.job["check"] = PY + ["no_such_check.py"]
        result = self.execute(4)
        self.assertEqual(result["calls"], [])
        self.assertEqual(result["reported_usd"], 0)
        self.assertFalse((self.out / "write").exists())
        self.assertIn("cannot run", result["reason"])

    def brief(self, code=0, cap="0.15"):
        self.answers.setdefault("brief/draft", DRAFT)
        printed = self.cli("brief", "--execute", "--cap-usd", cap, code=code)
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["exit"], code)
        self.assertEqual((self.out / "BRIEF.draft.md").exists(), code == 0)
        for folder in ("read", "write", "builds"):
            self.assertFalse((self.out / folder).exists(), folder)
        return printed, result

    def test_brief_plan_is_free(self):
        plan = self.cli("brief")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (1, 1, 0.15))
        self.assertEqual(plan["stages"]["brief"]["draft"]["model"], "haiku")
        self.job.update(brief_model="sonnet", effort="high")
        settings = self.cli("brief")["stages"]["brief"]["draft"]
        self.assertEqual((settings["model"], settings["effort"], settings["budget_usd"]), ("sonnet", "high", 0.1))
        self.cli("brief", "--execute", code=2)
        self.cli("brief", "--execute", "--cap-usd", "0.14", code=3)
        for model in ("gpt", "", 3):
            self.job["brief_model"] = model
            self.cli("brief", code=2)
        self.assertFalse(self.out.exists())

    def test_brief_writes_one_recorded_draft(self):
        self.job["brief_model"] = "sonnet"
        printed, result = self.brief()
        self.assertEqual(Path(printed["draft"]), self.out / "BRIEF.draft.md")
        self.assertEqual((printed["reported_usd"], printed["warnings"]), (0.012, []))
        self.assertEqual((self.out / "BRIEF.draft.md").read_text(encoding="utf8"), DRAFT + "\n")
        self.assertEqual([(c["name"], c["model"], c["cost_usd"]) for c in result["calls"]],
                         [("probe", "sonnet", 0.002), ("draft", "sonnet", 0.01)])
        steps = (self.out / "brief/1/steps.md").read_text()
        for text in ("Fix the first label", "Goal", "Must hold", "Keep", "120 words", "question mark"):
            self.assertIn(text, steps)
        self.assertIn("### answer.txt", (self.out / "brief/1/packets/draft.md").read_text())
        self.assertIn("BRIEF.draft.md", (self.out / "SUMMARY.md").read_text(encoding="utf8"))
        before = (self.out / "result.json").read_bytes()
        self.cli("brief", "--execute", "--cap-usd", "5", code=2)
        self.cli("brief", code=2)
        self.assertEqual((self.out / "result.json").read_bytes(), before)

    def test_brief_unknown_cost_is_reserved(self):
        self.answers["cost"] = None
        printed, result = self.brief()
        self.assertEqual((printed["unknown"], printed["reserved_usd"]), (1, 0.1))
        self.assertEqual(result["calls"][1]["reserved_usd"], 0.1)

    def test_brief_failures_leave_no_draft(self):
        clean = self.answers.copy()
        for i, (fault, code) in enumerate((
            ({"limit": "brief"}, 11),
            ({"missing": "brief"}, 4),
            ({"brief/draft": " \n"}, 4),
            ({"cost": 5}, 3),
        )):
            with self.subTest(fault=fault):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers = {**clean, **fault}  # Built per case: a red case must not leave its fault for the next.
                printed, result = self.brief(code)
                self.assertIsNone(printed["draft"])
                self.assertEqual(result["verdict"], "stopped")

    def test_brief_keeps_an_off_format_draft_with_warnings(self):
        self.answers["brief/draft"] = "## Goal\n" + "word " * 130
        printed, _ = self.brief()
        self.assertEqual(len(printed["warnings"]), 2)

    def test_brief_does_not_touch_the_confirmed_file(self):
        self.job["brief_file"] = "BRIEF.md"  # Named ahead of time. The user has not written it yet.
        self.brief()
        self.assertFalse((self.base / "BRIEF.md").exists())

    def test_confirmed_brief_follows_the_request_in_every_prompt(self):
        self.job.update(recipe="adversarial", brief_file="BRIEF.md")
        (self.base / "BRIEF.md").write_bytes(b"\xef\xbb\xbfGoal\r\nShow caf\xc3\xa9.\r\n")
        self.assertIs(self.cli("plan")["brief_file"], True)
        self.answers["challenge/w1"] = trace("challenge")
        self.execute()
        want = "Request: Fix the first label\nTargeted brief, confirmed by the user:\nGoal\nShow caf\u00e9.\n"
        stages = ("read", "write", "review", "challenge", "adjudicate", "repair", "recheck", "rechallenge")
        for stage in stages:
            self.assertIn(want, (self.out / stage / "1/steps.md").read_bytes().decode(), stage)

    def test_confirmed_brief_reaches_every_rung(self):
        self.gated(brief_file="BRIEF.md")
        (self.base / "BRIEF.md").write_text("Goal: x")
        self.answers["write/rung1"] = write("fails")
        self.execute()
        for stage in ("write", "repair2"):
            self.assertIn("confirmed by the user:\nGoal: x\n", (self.out / stage / "1/steps.md").read_text())

    def test_bad_brief_file_stops_before_launch(self):
        path = self.base / "BRIEF.md"
        self.job.update(recipe="quick", brief_file="BRIEF.md")
        run = ("run", "--execute", "--cap-usd", "5")
        self.cli(*run, code=2)
        for data in (b"", b" \r\n", b"x" * 4001, b"\xff", b"a\0b"):
            path.write_bytes(data)
            self.cli(*run, code=2)
        for name in (".", "", None, 3):
            self.job["brief_file"] = name
            self.cli(*run, code=2)
        self.assertFalse(self.out.exists())
        path.write_bytes(b"x" * 4000)
        self.job["brief_file"] = "BRIEF.md"
        self.execute()

    def test_no_brief_changes_nothing(self):
        self.job["recipe"] = "quick"
        self.assertNotIn("brief_file", self.cli("plan"))
        self.execute()
        self.assertNotIn("Targeted brief", (self.out / "write/1/steps.md").read_text())
        self.assertNotIn("draft", json.loads((self.out / "result.json").read_bytes()))

    def draft_check(self, code=0, cap="0.15"):
        self.job.setdefault("brief_file", "BRIEF.md")
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        self.answers.setdefault("check/draft", SCRIPT)
        printed = self.cli("check", "--execute", "--cap-usd", cap, code=code)
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["exit"], code)
        self.assertEqual((self.out / "CHECK.draft.py").exists(), code == 0)
        self.assertEqual(json.loads((self.base / "job.json").read_text()), self.job)
        self.assertEqual(list(self.base.rglob("RAN")), [])
        for folder in ("brief", "read", "write", "builds"):
            self.assertFalse((self.out / folder).exists(), folder)
        return printed, result

    def test_check_plan_is_free(self):
        self.job["brief_file"] = "BRIEF.md"
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        plan = self.cli("check")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (1, 1, 0.15))
        self.assertEqual((plan["recipe"], plan["stages"]["check"]["draft"]["model"]), ("check", "haiku"))
        self.job.update(check_model="sonnet", brief_model="opus", effort="high")
        settings = self.cli("check")["stages"]["check"]["draft"]
        self.assertEqual((settings["model"], settings["effort"], settings["budget_usd"]), ("sonnet", "high", 0.1))
        self.cli("check", "--execute", code=2)
        self.cli("check", "--execute", "--cap-usd", "0.14", code=3)
        for model in ("gpt", "", 3):
            self.job["check_model"] = model
            self.cli("check", code=2)
        self.assertFalse(self.out.exists())

    def test_check_needs_the_confirmed_brief_but_no_check_yet(self):
        self.cli("check", code=2)
        self.job["brief_file"] = "BRIEF.md"
        self.cli("check", code=2)
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        del self.job["check"]
        self.cli("plan", code=2)
        self.cli("run", "--execute", "--cap-usd", "5", code=2)
        self.cli("check")
        self.draft_check()

    def test_brief_needs_no_check_yet(self):
        # The route drafts the brief first and the check from it, so neither draft can ask for a check.
        self.gated()
        del self.job["check"]
        self.cli("plan", code=2)
        self.cli("run", "--execute", "--cap-usd", "5", code=2)
        self.assertEqual(self.cli("brief")["recipe"], "brief")
        self.assertFalse(self.out.exists())
        printed, _ = self.brief()
        self.assertEqual(printed["verdict"], "draft")

    def test_check_writes_one_recorded_draft_and_never_runs_it(self):
        self.job["check_model"] = "sonnet"
        printed, result = self.draft_check()
        self.assertEqual(Path(printed["draft"]), self.out / "CHECK.draft.py")
        self.assertEqual((printed["verdict"], printed["reported_usd"]), ("check_draft", 0.012))
        self.assertIs(printed["compiles"], True)
        self.assertEqual((self.out / "CHECK.draft.py").read_bytes().decode(), SCRIPT)
        self.assertEqual([(c["name"], c["model"], c["cost_usd"]) for c in result["calls"]],
                         [("probe", "sonnet", 0.002), ("draft", "sonnet", 0.01)])
        steps = (self.out / "check/1/steps.md").read_text()
        for text in ("Fix the first label", "confirmed by the user:\n" + CONFIRMED, "importlib", "hyphens", "Must hold",
                     "at least two Keep", "message", "network", "clock", "randomness", "UNDECIDED:"):
            self.assertIn(text, steps)
        self.assertIn("### answer.txt", (self.out / "check/1/packets/draft.md").read_text())
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        for text in ("(CHECK.draft.py)", "Read", "`check`", "has not been run"):
            self.assertIn(text, summary)
        self.cli("check", "--execute", "--cap-usd", "5", code=2)

    def test_check_strips_one_fence_and_reports_compiles(self):
        inner = 'NOTE = """\n```\ninside\n```\n"""\n'
        for i, (reply, want, compiles) in enumerate((
            (f"```python\n{SCRIPT}```\n", SCRIPT, True),
            (f"```\r\n{SCRIPT}\r\n```", SCRIPT, True),
            (f"~~~py\n{SCRIPT}~~~", SCRIPT, True),
            (f"```python\n{inner}```", inner, True),
            (inner, inner, True),
            (f"Here it is:\n```python\n{SCRIPT}```", f"Here it is:\n```python\n{SCRIPT}```\n", False),
            ("x = 1\0", "x = 1\0\n", False),
            ("(" * 5000, "(" * 5000 + "\n", False),
        )):
            with self.subTest(i=i):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["check/draft"] = reply
                printed, _ = self.draft_check()
                self.assertIs(printed["compiles"], compiles)
                self.assertEqual((self.out / "CHECK.draft.py").read_bytes().decode(), want)
                summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
                self.assertEqual("does not compile" in summary, not compiles)

    def test_check_undecided_writes_no_script(self):
        # An annotation such as "UNDECIDED: x" is valid Python, so it must be caught before compile().
        for i, reply in enumerate(("UNDECIDED: rounding", "```\nUNDECIDED: rounding\n```", "UNDECIDED: rounding\nMore.")):
            with self.subTest(reply=reply):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["check/draft"] = reply
                printed, result = self.draft_check(6)
                self.assertEqual((printed["verdict"], printed["draft"]), ("undecided", None))
                self.assertEqual((printed["reported_usd"], result["verdict"]), (0.012, "undecided"))
                self.assertIn("rounding", printed["reason"])
                self.assertIn("rounding", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_check_undecided_behind_markup_or_in_other_case(self):
        # "# UNDECIDED: x" is a comment, so as a script it would compile and pass everything.
        for i, reply in enumerate((
            "# UNDECIDED: rounding",
            "undecided: rounding",
            "**Undecided:** rounding",
            "`UNDECIDED: rounding`",
            "```python\n\n  ## undecided: rounding\n```",
        )):
            with self.subTest(reply=reply):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["check/draft"] = reply
                printed, _ = self.draft_check(6)
                self.assertEqual((printed["verdict"], printed["draft"]), ("undecided", None))
                self.assertTrue(printed["reason"].startswith("rounding"), printed["reason"])

    def test_check_undecided_counts_on_the_first_line_only(self):
        self.answers["check/draft"] = "# Checks the label.\n# UNDECIDED: nothing\n" + SCRIPT
        printed, _ = self.draft_check()
        self.assertEqual(printed["verdict"], "check_draft")

    def test_check_unknown_cost_is_reserved(self):
        self.answers["cost"] = None
        printed, _ = self.draft_check()
        self.assertEqual((printed["unknown"], printed["reserved_usd"]), (1, 0.1))

    def test_check_failures_leave_no_draft(self):
        clean = self.answers.copy()
        for i, (fault, code) in enumerate((
            ({"limit": "check"}, 11),
            ({"missing": "check"}, 4),
            ({"check/draft": " \n"}, 4),
            ({"check/draft": "```python\n\n```"}, 4),
            ({"check/draft": "```python\n```"}, 4),
            ({"cost": 5}, 3),
        )):
            with self.subTest(fault=fault):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers = {**clean, **fault}  # Built per case: a red case must not leave its fault for the next.
                printed, result = self.draft_check(code)
                self.assertEqual((printed["draft"], result["verdict"]), (None, "stopped"))

    def python_job(self, reply=FUNCTION, **files):
        """An all-Python job. Names hold a hyphen and the two modules import each other."""
        sources = {
            "price-list.py": "import tax\ndef total(rows):\n    return sum(rows) * tax.rate() // 2\n",
            "tax.py": "import importlib\ndef rate():\n    return 2\n"
            "def both():\n    return importlib.import_module('price-list').total([1])\n",
        } | files
        for name, text in sources.items():
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_text(text)
        self.job.update(files=list(sources), brief_file="BRIEF.md")
        self.job.pop("editable", None)
        self.answers["check/draft"] = reply

    def fresh(self, name):
        self.job["output"], self.out = name, self.base / name

    def standalone(self, sources=None, flags=PY[1:]):
        """Run the written draft from a scratch folder that holds only the job's files."""
        with tempfile.TemporaryDirectory(dir=self.base) as folder:
            for name in self.job["files"]:
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text((sources or {}).get(name) or (self.src / name).read_text())
            ran = subprocess.run(
                [sys.executable, *flags, self.out / "CHECK.draft.py"], cwd=folder, capture_output=True, text=True, timeout=30
            )
            self.assertEqual(list(Path(folder).rglob("__pycache__")), [])
        if ran.returncode:
            self.assertEqual(len(ran.stderr.splitlines()), 1, ran.stderr)
        return ran.returncode, ran.stderr

    def steps(self):
        return (self.out / "check/1/steps.md").read_text()

    def test_check_asks_for_one_function_when_every_file_is_python(self):
        self.python_job()
        plan = self.cli_check_plan()
        printed, result = self.draft_check()
        steps = self.steps()
        for text in ("Write a Python function check(m).", "the file name without .py", "with a short message on every assert",
                     "exactly one line: UNDECIDED: and what is missing", "starts with def check(m): with no prose and no code fence",
                     "Request: Fix the first label", "confirmed by the user:\n" + CONFIRMED):
            self.assertIn(text, steps)
        for text in ("importlib", "complete Python script", "sys.path"):
            self.assertNotIn(text, steps)
        self.assertEqual((printed["verdict"], printed["compiles"], printed["warnings"]), ("check_draft", True, []))
        self.assertIn("\n" + FUNCTION, (self.out / "CHECK.draft.py").read_text())
        self.fresh("script")
        self.job["check_form"] = "script"
        self.assertEqual(self.cli_check_plan(), plan | {"output": "script"})
        self.answers["check/draft"] = SCRIPT
        self.assertEqual(self.draft_check()[1].keys(), result.keys())

    def cli_check_plan(self):
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        return self.cli("check")

    def test_function_draft_runs_alone_and_exits_0_or_1(self):
        self.python_job()
        self.draft_check()
        self.assertEqual(self.standalone(), (0, ""))
        self.assertEqual(self.standalone(flags=[])[0], 0)
        good = (self.src / "price-list.py").read_text()
        for broken, want in (
            (good.replace("sum(rows)", "len(rows)"), "Must hold: the total adds up"),
            (good.replace("sum(rows)", "rows.nope"), "AttributeError"),
            (good + "def (:\n", "cannot load price-list.py: SyntaxError"),
            (good + "raise SystemExit(2)\n", "SystemExit"),
            (good + "import no_such_module\n", "no_such_module"),
        ):
            with self.subTest(want=want):
                code, line = self.standalone({"price-list.py": broken})
                self.assertEqual(code, 1)
                self.assertIn(want, line)
        code, line = self.standalone(flags=["-O"])  # -O drops every assert, so a pass would mean nothing.
        self.assertEqual(code, 1)
        self.assertIn("-O", line)

    def test_function_draft_never_exits_2_or_passes_on_an_early_exit(self):
        for code in (0, 2):
            self.fresh(f"out{code}")
            self.python_job(f"def check(m):\n    raise SystemExit({code})")
            self.draft_check()
            self.assertEqual(self.standalone()[0], 1)

    def test_function_draft_loads_modules_that_import_each_other_in_any_order(self):
        # Python itself loads this pair only from second.py, and both names must stay one module each.
        files = {
            "first.py": "from second import base\ndef top():\n    return base() + 1\n",
            "second.py": "class Bad(Exception):\n    pass\ndef base():\n    return 1\nfrom first import top\n"
            "def fail():\n    raise Bad\n",
        }
        reply = (
            "def check(m):\n    assert m['first'].top() == 2, 'top'\n    assert m['second'].top is m['first'].top, 'one copy'\n"
            "    assert m['first'].base is m['second'].base, 'one copy'\n    assert m['tax'].both() == 1, 'both'"
        )
        self.python_job(reply, **files)
        for i in range(2):
            with self.subTest(i=i):
                self.fresh(f"out{i}")
                self.job["files"].reverse()
                self.draft_check()
                self.assertEqual(self.standalone(), (0, ""))
                self.assertEqual(self.standalone({"first.py": files["first.py"].replace("+ 1", "+ 2")})[0], 1)

    def test_function_draft_loads_folders_and_names_shared_with_the_library(self):
        files = {
            "pkg/one.py": "from .two import two\ndef three():\n    return two() + 1\n",
            "pkg/two.py": "def two():\n    return 2\n",
            "app/main.py": "import helper\nimport pkg.one\nimport queue\ndef go():\n"
            "    return helper.four, pkg.one.three(), queue.mine\n",
            "app/helper.py": "def four():\n    return 4\n",
            "queue.py": "mine = True\n",
        }
        reply = "def check(m):\n    assert m['main'].go() == (m['helper'].four, 3, True), 'go'\n    assert m['queue'].mine, 'mine'"
        self.python_job(reply, **files)
        for i in range(2):
            with self.subTest(i=i):
                self.fresh(f"out{i}")
                self.job["files"].reverse()
                self.draft_check()
                self.assertEqual(self.standalone(), (0, ""))
                self.assertEqual(self.standalone({"pkg/two.py": "def two():\n    return 5\n"})[0], 1)

    def test_function_reply_may_be_fenced_or_undecided(self):
        self.python_job(f"```python\n{FUNCTION}```")
        printed, _ = self.draft_check()
        self.assertIs(printed["compiles"], True)
        self.assertNotIn("```", (self.out / "CHECK.draft.py").read_text())
        self.assertEqual(self.standalone(), (0, ""))
        self.fresh("out2")
        self.answers["check/draft"] = "UNDECIDED: rounding"
        printed, _ = self.draft_check(6)
        self.assertEqual((printed["verdict"], printed["draft"], printed["reason"]), ("undecided", None, "rounding"))
        self.assertIn("def check(m)", self.steps())

    def test_unusable_function_reply_is_kept_with_a_warning_and_cannot_pass(self):
        for i, reply in enumerate((
            "Here it is:\n" + FUNCTION,
            "# Nothing to check.",
            "def check(m, extra):\n    pass",
            "def check(m):\n    assert (",
            FUNCTION + "check(m)",
            FUNCTION + "print(m)\\",
        )):
            with self.subTest(reply=reply):
                self.fresh(f"out{i}")
                self.python_job(reply)
                printed, _ = self.draft_check()
                self.assertEqual((printed["verdict"], printed["compiles"]), ("check_draft", False))
                self.assertTrue(printed["warnings"])
                self.assertIn("Warning", (self.out / "SUMMARY.md").read_text(encoding="utf8"))
                self.assertIn(reply, (self.out / "CHECK.draft.py").read_text())
                ran = subprocess.run([*PY, self.out / "CHECK.draft.py"], cwd=self.src, capture_output=True, timeout=30)
                self.assertEqual(ran.returncode, 1)

    def test_check_form_follows_the_files_unless_the_job_forces_it(self):
        self.python_job()
        self.job["files"].append("answer.txt")
        self.draft_check()
        self.assertIn("Return only one complete Python script", self.steps())
        self.assertNotIn("check(m)", self.steps())
        self.fresh("out2")
        self.job["check_form"] = "function"
        self.cli("check", code=2)
        self.assertIn("answer.txt", self.stderr)
        self.assertIn("check_form", self.stderr)
        self.job["files"].pop()
        self.answers["check/draft"] = FUNCTION
        self.draft_check()
        self.assertIn("function check(m)", self.steps())
        self.fresh("out3")
        for value in ("other", "", None, True, []):
            self.job["check_form"] = value
            self.cli("check", code=2)
            self.assertIn("check_form must be", self.stderr)
        self.job["check_form"] = "script"
        self.answers["check/draft"] = SCRIPT
        self.draft_check()
        self.assertIn("Return only one complete Python script", self.steps())
        self.assertEqual((self.out / "CHECK.draft.py").read_text(), SCRIPT)

    def test_two_files_with_one_module_name_keep_the_script_form(self):
        self.python_job(SCRIPT, **{"old/tax.py": "x = 1\n"})
        self.draft_check()
        self.assertIn("Return only one complete Python script", self.steps())
        self.fresh("out2")
        self.job["check_form"] = "function"
        self.cli("check", code=2)
        self.assertIn("same module name", self.stderr)

    def unconfirmed(self, text, **job):
        self.job.update(recipe="quick", brief_file="BRIEF.md", **job)
        (self.base / "BRIEF.md").write_bytes(text.encode())

    def test_guess_marks_stop_every_command_before_launch(self):
        first = "- " + "long " * 20 + "guess?"
        self.unconfirmed(f"## Goal\nIt reads ok.\n{first}\n- Another?\n")
        paid = ("--execute", "--cap-usd", "5")
        for args in (("check",), ("check", *paid), ("plan",), ("run",), ("run", *paid)):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args, code=2), {})
                self.assertIn("2 unconfirmed lines", self.stderr)
                self.assertIn(f'"{first[:80]}"', self.stderr)
                self.assertNotIn(first[:81], self.stderr)
                for text in ("correct or confirm each line", "remove its question mark", "allow_unconfirmed_brief"):
                    self.assertIn(text, self.stderr)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.base / "launched").exists())
        self.job["allow_unconfirmed_brief"] = False
        self.cli("plan", code=2)
        self.assertIn("2 unconfirmed lines", self.stderr)

    def test_guess_marks_are_found_behind_trailing_markup(self):
        for line in ("**Guess?**", "`Guess?`", "_Guess?_", "Guess? ", "**`Guess?`** \t", "Guess? ** _", "Guess?\r", "?"):
            with self.subTest(line=line):
                self.unconfirmed(f"Goal\n{line}\nLast.")
                self.cli("plan", code=2)
                self.assertIn("1 unconfirmed line:", self.stderr)

    def test_guess_marks_are_found_behind_closing_punctuation(self):
        for line in ("(Guess?)", 'It says "guess?"', "[Guess?]", "Guess?'", "Guess\uff1f", "**(Guess?)**"):
            with self.subTest(line=line):
                self.unconfirmed(f"Goal\n{line}\nLast.")
                self.cli("plan", code=2)
                self.assertIn("1 unconfirmed line:", self.stderr)

    def test_a_question_mark_inside_a_line_is_not_a_guess(self):
        self.unconfirmed("Is it ok? Yes.\n- The pattern `a?b` stays.\n- `x?` is kept.\n**Why?** Because.")
        self.job["allow_unconfirmed_brief"] = True
        plan = self.cli("plan")
        self.assertNotIn("unconfirmed_brief_lines", plan)
        del self.job["allow_unconfirmed_brief"]
        self.assertEqual(self.cli("plan"), plan)
        self.assertNotIn("unconfirmed_brief_lines", self.execute())

    def test_allowed_guess_marks_are_counted_in_plan_and_result(self):
        self.unconfirmed("Goal?\n- Another?", allow_unconfirmed_brief=True)
        for command in ("plan", "check"):
            self.assertEqual(self.cli(command)["unconfirmed_brief_lines"], 2)
        self.assertEqual(self.execute()["unconfirmed_brief_lines"], 2)
        self.assertTrue((self.base / "launched").exists())
        steps = (self.out / "write/1/steps.md").read_text()
        self.assertIn('NOT confirmed these lines of it: ["Goal?", "- Another?"]', steps)
        self.assertIn("The brief:\nGoal?\n- Another?\n", steps)
        self.job["output"] = "out2"
        self.answers["check/draft"] = SCRIPT
        self.cli("check", "--execute", "--cap-usd", "0.15")
        result = json.loads((self.base / "out2/result.json").read_bytes())
        self.assertEqual(result["unconfirmed_brief_lines"], 2)

    def test_allow_unconfirmed_brief_needs_a_boolean(self):
        for text in ("Goal?", "Goal."):
            for value in ("true", 1, 0, None, []):
                with self.subTest(text=text, value=value):
                    self.unconfirmed(text, allow_unconfirmed_brief=value)
                    self.cli("plan", code=2)
                    self.assertIn("allow_unconfirmed_brief must be true or false", self.stderr)

    def test_allow_unconfirmed_brief_without_a_brief_changes_nothing(self):
        self.job["recipe"] = "quick"
        plan = self.cli("plan")
        self.job["allow_unconfirmed_brief"] = True
        self.assertEqual(self.cli("plan"), plan)
        self.assertNotIn("unconfirmed_brief_lines", self.execute())

    def test_brief_says_how_many_lines_need_an_answer(self):
        for i, (draft, want) in enumerate((
            (DRAFT, "1 line ends with a question mark"),
            (DRAFT + "\n- **More?**", "2 lines end with a question mark"),
            (CONFIRMED, "0 lines end with a question mark"),
        )):
            with self.subTest(want=want):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["brief/draft"] = draft
                printed, _ = self.brief()
                summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
                for text in (printed["reason"], summary):
                    self.assertIn(want, text)
                    (self.assertNotIn if want.startswith("0") else self.assertIn)("corrected or confirmed before the brief can be used", text)

    def test_brief_ignores_marks_in_an_older_brief_file(self):
        self.unconfirmed("Goal?")
        self.brief()

    def test_check_model_changes_nothing_else(self):
        self.job["recipe"] = "quick"
        plan = self.cli("plan")
        self.job["check_model"] = "sonnet"
        self.assertEqual(self.cli("plan"), plan)
        self.assertNotIn("compiles", self.execute())

    def stopped(self, stage, code=11, out="out", **job):
        """A first run that stops at a usage limit in one stage. The launches after it are counted."""
        self.job.update(job)
        log = "from pathlib import Path\nwith Path(__file__).with_name('launches').open('a') as f:\n"
        (self.base / "stub.py").write_text(log + "    f.write(Path.cwd().parent.name + ' ')\n" + STUB)
        self.answers["limit"] = stage
        self.job["output"], self.out = out, self.base / out
        result = self.execute(code)
        self.answers.pop("limit")
        self.job["output"], self.out = "again", self.base / "again"
        (self.base / "launches").unlink()
        return result

    def launches(self):
        path = self.base / "launches"
        return path.read_text().split() if path.exists() else []

    def resume(self, code=0, cap="5", prior="out"):
        self.cli("run", "--execute", "--cap-usd", cap, "--reuse", prior, code=code)
        return json.loads((self.out / "result.json").read_bytes())

    def test_reuse_pays_only_for_the_unfinished_stages(self):
        first = self.stopped("review")
        self.assertEqual(first["reported_usd"], 0.024)
        full = self.cli("plan")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([(s["stage"], s["names"]) for s in plan["reuse"]["stages"]], [("read", ["reader"]), ("write", ["w1"])])
        self.assertEqual((full["ceiling_usd"], plan["ceiling_usd"], plan["reuse"]["full_ceiling_usd"]), (0.75, 0.6, 0.75))    # the writer heard the check, so it may be paid again
        self.assertEqual((plan["agents"], plan["probes"]), (4, 4))
        self.assertEqual(plan["reuse"]["pays_from"]["stage"], "review")
        self.assertFalse(self.out.exists())
        self.cli("run", "--execute", "--cap-usd", "0.59", "--reuse", "out", code=3)
        before = {p: p.read_bytes() for p in (self.base / "out").rglob("*") if p.is_file()}
        self.answers["write/w1"] = write("a second call would answer this")
        result = self.resume(cap="0.6")
        self.assertEqual(self.launches(), ["review"])
        self.assertEqual({p: p.read_bytes() for p in (self.base / "out").rglob("*") if p.is_file()}, before)
        self.assertIn(b"+ok", (self.out / "selected.patch").read_bytes())
        self.assertEqual([(c["stage"], c["name"]) for c in result["calls"]], [("review", "probe"), ("review", "w1")])
        self.assertEqual((result["reported_usd"], result["input_tokens"], result["output_tokens"]), (0.012, 150, 20))
        self.assertEqual((result["reuse"]["from"], result["reuse"]["original_usd"]), ("out", 0.024))
        marks = {s["stage"]: s.get("reused") for s in result["stages"] if s.get("batch")}
        self.assertEqual(marks, {"read": True, "write": True, "review": None})
        for stage in ("read", "write"):
            self.assertEqual(json.loads((self.out / stage / "1/reused.json").read_bytes())["from"], "out")
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("| Write | w1 | Reused |", summary)
        self.assertIn("US$0.024000", summary)

    def test_reuse_after_a_kill_needs_no_result_file(self):
        self.stopped("review")
        (self.base / "out/result.json").unlink()
        (self.base / "out/SUMMARY.md").unlink()
        self.resume()
        self.assertEqual(self.launches(), ["review"])

    def test_without_the_flag_nothing_is_reused(self):
        self.stopped("review")
        result = self.execute()
        self.assertEqual(self.launches(), ["read", "write", "review"])
        self.assertNotIn("reuse", result)
        self.assertNotIn("reuse", json.loads((self.out / "plan.json").read_bytes()))

    def test_reuse_chains_and_reports_each_cost_once(self):
        self.assertEqual(self.stopped("write")["reported_usd"], 0.012)
        # The middle run pays for its own writer before it stops, at a price no other call has.
        self.answers.update(limit="review", cost=0.02)
        self.assertEqual(self.resume(11)["reported_usd"], 0.022)
        self.assertEqual(self.launches(), ["write", "review"])
        del self.answers["limit"], self.answers["cost"]
        self.job["output"], self.out = "third", self.base / "third"
        (self.base / "launches").unlink()
        result = self.resume(prior="again")
        self.assertEqual(self.launches(), ["review"])
        # 0.012 from the first run and 0.022 from the second: neither lost, neither counted twice.
        self.assertEqual((result["reported_usd"], result["reuse"]["original_usd"]), (0.012, 0.034))

    def test_changed_inputs_are_never_reused(self):
        (self.base / "BRIEF.md").write_text("Goal: x")
        self.stopped("review", brief_file="BRIEF.md")
        base = json.dumps(self.job)
        everything, later = ["read", "write", "review"], ["write", "review"]
        for i, (job, want) in enumerate((
            ({"request": "Fix label one"}, everything),
            ({"model": "sonnet"}, everything),
            ({"effort": "high"}, everything),
            ({"recipe": "adversarial"}, [*everything, "challenge"]),
            ({"files": ["locked.txt", "answer.txt"]}, everything),
            ({"editable": ["answer.txt", "locked.txt"]}, everything),
            ({"stages": {"write": {"model": "sonnet"}}}, later),
            ({"stages": {"write": {"effort": "high"}}}, later),
            ({"stages": {"write": {"instruction": "Be brief."}}}, later),
            ({"budget_usd": 0.2, "jobs": 1}, ["review"]),
            ({"brief_file": "BRIEF2.md"}, everything),
        )):
            with self.subTest(job=job):
                (self.base / "BRIEF2.md").write_text("Goal: y")
                self.job = json.loads(base) | job | {"output": f"r{i}"}
                self.out = self.base / f"r{i}"
                (self.base / "launches").unlink(missing_ok=True)
                plan = self.cli("plan", "--reuse", "out")
                reused = [s["stage"] for s in plan["reuse"]["stages"]]
                self.assertEqual(reused, [s for s in ("read", "write") if s not in want])
                self.assertIn("why", plan["reuse"]["pays_from"])
                self.resume(cap=str(plan["ceiling_usd"]))
                self.assertEqual(self.launches(), want)

    def test_line_ending_change_is_a_changed_file(self):
        # The numbered packet looks the same for both endings, so the prompt alone cannot show this.
        self.stopped("review")
        (self.src / "locked.txt").write_bytes(b"read only\n")
        self.assertEqual(self.cli("plan", "--reuse", "out")["reuse"]["stages"], [])
        result = self.resume()
        self.assertEqual(self.launches(), ["read", "write", "review"])
        self.assertEqual(result["reuse"]["stages"], [])

    def test_unfinished_or_damaged_stages_are_paid_again(self):
        def edit(path, old, new):
            path.write_text(path.read_text().replace(old, new))

        self.stopped("review")
        answers = self.base / "out/write/1/answers"
        kept = {p: p.read_bytes() for p in answers.iterdir()}
        for i, damage in enumerate((
            lambda: (answers / "results.jsonl").unlink(),
            lambda: (answers / "probes.jsonl").unlink(),
            lambda: (answers / "w1.answer.md").unlink(),
            lambda: edit(answers / "results.jsonl", '"ok": true', '"ok": false'),
            lambda: edit(answers / "results.jsonl", '"ok": true', '"answer_bytes": 3, "ok": true'),
            lambda: (answers / "w1.answer.md").write_text("not json"),
            lambda: edit(answers / "w1.answer.md", '"line": 1', '"line": 9'),
            lambda: edit(answers.parent / "steps.md", "Request", "request"),
        )):
            with self.subTest(i=i):
                for path, raw in kept.items():
                    path.write_bytes(raw)
                damage()
                self.job["output"], self.out = f"d{i}", self.base / f"d{i}"
                (self.base / "launches").unlink(missing_ok=True)
                self.assertEqual([s["stage"] for s in self.cli("plan", "--reuse", "out")["reuse"]["stages"]], ["read"])
                self.resume()
                self.assertEqual(self.launches(), ["write", "review"])

    def test_reuse_in_a_contest_keeps_finished_batches(self):
        self.stopped("contest", recipe="contest", adversarial=True, writers=[{}, {"model": "sonnet"}])
        full = self.cli("plan")["ceiling_usd"]
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read", "write", "write", "review", "challenge"])
        # Which writers get a review depends on the local checks, so only the first two stages lower the ceiling.
        self.assertEqual([s["depends_on_checks"] for s in plan["reuse"]["stages"]], [False] * 3 + [True] * 2)
        self.assertAlmostEqual(full - plan["ceiling_usd"], 0.45)
        self.assertAlmostEqual(full - plan["reuse"]["ceiling_if_checks_repeat_usd"], 0.95)
        self.resume()
        self.assertEqual(self.launches(), ["contest"])

    def test_reuse_drops_later_stages_when_the_check_changes(self):
        self.stopped("contest", recipe="contest")
        (self.base / "check.py").write_text(JOB_CHECK.replace("('ok','okay')", "('okay',)"))
        plan = self.cli("plan", "--reuse", "out")
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["review"], "w2"))

    def test_reuse_climbs_a_ladder_from_the_stopped_rung(self):
        self.gated()
        self.answers["write/rung1"] = "not json"
        self.answers["repair2/rung2"] = write("fails")
        self.stopped("repair3")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([r["ceiling_usd"] for r in plan["ladder"]], [0, 0.15, 0.15])
        self.assertEqual((plan["ceiling_usd"], plan["reuse"]["ceiling_if_checks_repeat_usd"]), (0.3, 0.15))
        result = self.resume()
        self.assertEqual(self.launches(), ["repair3"])
        self.assertEqual([r.get("reused") for r in result["ladder"]], [True, True, None])
        self.assertEqual([r["reported_usd"] for r in result["ladder"]], [0, 0, 0.012])

    def test_reuse_pays_again_for_an_unusable_challenge_only(self):
        self.answers["challenge/w1"] = trace("clear", "absent")
        self.stopped("none", 4, recipe="adversarial")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read", "write", "review"])
        self.answers["challenge/w1"] = trace("clear")
        self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual(self.launches(), ["challenge"])

    def test_reuse_of_everything_is_free(self):
        self.stopped("none", 0, recipe="quick")
        self.assertEqual(self.cli("plan", "--reuse", "out")["ceiling_usd"], 0)
        result = self.resume(cap="0.01")
        self.assertEqual((self.launches(), result["calls"], result["verdict"]), ([], [], "fix"))

    def test_planned_reuse_that_fails_stops_before_paying(self):
        self.stopped("review")
        (self.base / "pack.py").write_text(PACK.replace('body += "### "', 'body += "#### "'))
        result = self.resume(4)
        self.assertEqual((self.launches(), result["calls"]), ([], []))
        self.assertIn("planned reuse of read", result["reason"])

    def outcome(self, result):
        """What a run concluded, without its costs or reuse marks."""
        keys = ("verdict", "exit", "reason", "selected", "patch", "candidates")
        stages = [(s["stage"], s.get("names", s.get("name")), s.get("exit") or 0) for s in result["stages"]]
        return {k: result[k] for k in keys} | {"stages": stages}

    def reader_unchanged(self, **job):
        self.job.update(check=PY + ["-c", "pass"], **job)
        self.answers["read/reader"] = dict(APPROVE, reason="already met")
        self.answers["review/reader"] = APPROVE
        self.answers["challenge/reader"] = trace("clear", "bad")

    def test_reuse_after_reader_unchanged_and_passing_check(self):
        """A resumed run ends like an uninterrupted one and pays only for the stopped stage."""
        for recipe, stop, kept, ceilings in (
            ("review", "review", ["read"], (0.6, 0.45)),
            ("adversarial", "challenge", ["read", "review"], (1.2, 0.9)),
        ):
            with self.subTest(recipe=recipe):
                self.reader_unchanged(recipe=recipe, output=recipe + "-whole")
                self.out = self.base / self.job["output"]
                whole = self.execute()
                self.assertEqual((whole["verdict"], whole["selected"]), ("unchanged", "reader"))
                self.stopped(stop, out=recipe)
                self.job["output"], self.out = recipe + "-again", self.base / (recipe + "-again")
                plan = self.cli("plan", "--reuse", recipe)
                self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], kept)
                self.assertEqual(plan["reuse"]["pays_from"]["stage"], stop)
                # The cap still covers a writer and its review, in case the check fails this time.
                self.assertEqual((plan["ceiling_usd"], plan["reuse"]["ceiling_if_checks_repeat_usd"]), ceilings)
                result = self.resume(cap=str(plan["ceiling_usd"]), prior=recipe)
                self.assertEqual(self.launches(), [stop])
                self.assertEqual(self.outcome(result), self.outcome(whole))
                self.assertEqual(result["reported_usd"], 0.012)
                shown = self.packet(stop, "reader")
                self.out = self.base / f"{recipe}-whole"
                self.assertEqual(shown, self.packet(stop, "reader"))

    def test_reuse_keeps_a_rejected_reader_and_its_repair(self):
        self.reader_unchanged()
        self.answers["review/reader"] = dict(APPROVE, status="fix", reason="line 1 is still bad")
        self.stopped("recheck")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read", "review", "repair"])
        self.assertEqual([s["depends_on_checks"] for s in plan["reuse"]["stages"]], [False, True, True])
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["recheck"], "retry"))

    def test_reuse_pays_a_writer_when_the_free_check_starts_to_fail(self):
        self.reader_unchanged(recipe="adversarial")
        self.stopped("challenge")
        self.job["check"] = PY + [str(self.base / "check.py")]
        plan = self.cli("plan", "--reuse", "out")
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["write", "review", "challenge"], "w1"))
        self.assertIn("exited 1 on the untouched files", json.dumps(self.packet("review", "w1")))

    def test_reuse_reviews_the_reader_when_the_free_check_starts_to_pass(self):
        """The finished writer and its review are not evidence for the reader's own verdict."""
        self.stopped("challenge", recipe="adversarial")
        self.reader_unchanged()
        self.answers["read/reader"] = APPROVE
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual(
            [(s["stage"], s["depends_on_checks"]) for s in plan["reuse"]["stages"]],
            [("read", False), ("write", True), ("review", True)],
        )
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["review", "challenge"], "reader"))

    def test_reuse_never_keeps_a_writer_told_another_check_outcome(self):
        self.stopped("review")
        path = self.base / "check.py"
        path.write_text(path.read_text().replace("else 1)", "else 3)"))
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual(plan["ceiling_usd"], 0.6)          # the plan already allows for paying the writer again
        result = self.resume(cap="0.6")
        self.assertEqual((self.launches(), result["selected"]), (["write", "review"], "w1"))
        self.assertIn("exited 3 on the untouched files", json.dumps(self.packet("write", "w1")))

    def test_reuse_pays_again_when_the_writer_never_heard_the_verdict(self):
        self.stopped("review")
        path = self.base / "out/write/1/packets/w1.md"
        text = path.read_text()
        verdict = ', "reader_verdict": "unchanged, but the check exited 1 on the untouched files"'
        self.assertIn(verdict, text)
        path.write_bytes(text.replace(verdict, "").encode())
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read"])
        self.assertIn("reader", plan["reuse"]["pays_from"]["why"])
        self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual(self.launches(), ["write", "review"])

    def test_reuse_without_a_reader(self):
        self.stopped("review", stages={"read": False})
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["write"])
        self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual(self.launches(), ["review"])

    def test_reuse_needs_an_earlier_output(self):
        for prior in ("absent", "src"):
            self.cli("plan", "--reuse", prior, code=2)
            self.cli("run", "--execute", "--cap-usd", "5", "--reuse", prior, code=2)
        (self.base / "bad").mkdir()
        (self.base / "bad/plan.json").write_text("[]")
        self.cli("plan", "--reuse", "bad", code=2)
        self.cli("brief", "--reuse", "bad", code=2)
        self.assertIn("plan and run only", self.stderr)
        self.assertFalse(self.out.exists())

    # Pairs: two calls for a small, targeted job, and the packet Prefetch built for it.

    def test_build_review_is_one_builder_and_one_reviewer(self):
        self.job.update(recipe="build-review", stages={"review": {"model": "opus", "budget_usd": 0.2}})
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (2, 2, 0.4))
        result = self.execute()
        self.assertEqual(result["selected"], "w1")
        self.assertEqual([c["stage"] for c in result["calls"] if c["name"] != "probe"], ["write", "review"])

    def test_a_rejected_build_stops_with_the_reviewers_reason(self):
        self.job.update(recipe="build-review")
        self.answers["review/w1"] = {"status": "fix", "edits": [], "reason": "The last label is still wrong"}
        result = self.execute(code=6)
        self.assertIn("The last label is still wrong", result["reason"])
        self.assertFalse((self.out / "repair").exists())

    def test_a_build_that_fails_its_check_is_not_sent_to_the_reviewer(self):
        self.job.update(recipe="build-review")
        self.answers["write/w1"] = write("wrong")
        result = self.execute(code=6)
        self.assertIn("check exit 1", result["reason"])
        self.assertFalse((self.out / "review").exists())

    def test_read_write_is_one_reader_and_one_writer(self):
        self.job.update(recipe="read-write")
        self.answers["read/reader"] = {"status": "fix", "edits": [], "reason": "Line 1 must read ok"}
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["ceiling_usd"]), (2, 0.3))
        result = self.execute()
        self.assertEqual([c["stage"] for c in result["calls"] if c["name"] != "probe"], ["read", "write"])
        self.assertIn("Line 1 must read ok", (self.out / "write/1/packets/w1.md").read_text())

    def test_read_write_with_nothing_to_do_calls_no_writer(self):
        self.job.update(recipe="read-write", check=PY + ["-c", "pass"])
        result = self.execute()
        self.assertEqual((result["verdict"], result["selected"]), ("unchanged", "reader"))
        self.assertFalse((self.out / "write").exists())

    def test_pairs_take_no_stage_they_do_not_have(self):
        for recipe, stage in (("build-review", "read"), ("build-review", "repair"), ("read-write", "review")):
            self.job.update(recipe=recipe, stages={stage: {"model": "opus"}})
            self.cli("plan", code=2)
            self.assertIn("unknown or unused stage", self.stderr)

    def test_every_stage_sees_the_prefetched_context(self):
        self.job.update(recipe="build-review", context="PREFETCH.md")
        (self.base / "PREFETCH.md").write_bytes("# Context packet\r\ndesk.py calls label() h\u00e9re\r\n".encode())
        self.assertTrue(self.cli("plan")["context"])
        self.execute()
        for packet in ("write/1/packets/w1.md", "review/1/packets/w1.md"):
            text = (self.out / packet).read_text(encoding="utf-8")
            self.assertIn("desk.py calls label() h\u00e9re", text)
            self.assertLess(text.index("ORIGINAL FILES"), text.index("PREFETCHED CONTEXT"))

    def test_a_context_that_cannot_be_used_is_refused_before_any_spend(self):
        self.job.update(recipe="build-review", context="PREFETCH.md")
        for raw, why in ((None, "context does not exist"), (b"", "context is empty"), (b"\xff\xfe\x00", "context is empty or not UTF-8"), (b"x" * 300_001, "context is over 300,000 bytes")):
            if raw is not None:
                (self.base / "PREFETCH.md").write_bytes(raw)
            self.cli("run", "--execute", "--cap-usd", "5", code=2)
            self.assertIn(why, self.stderr)
        self.assertFalse((self.base / "launched").exists())

    def test_a_changed_context_is_never_reused(self):
        self.job.update(recipe="build-review", context="PREFETCH.md")
        (self.base / "PREFETCH.md").write_text("one")
        self.answers["limit"] = "review"
        self.execute(code=11)
        self.answers.pop("limit")
        self.job["output"] = "again"
        same = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in same["reuse"]["stages"]], ["write"])
        (self.base / "PREFETCH.md").write_text("two")
        other = self.cli("plan", "--reuse", "out")
        self.assertEqual(other["reuse"]["stages"], [])


RUN = ["run", "job.json", "--execute", "--cap-usd", "5", "--launcher", "stub.py"]
STOPS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)]


@pytest.fixture
def handlers():
    """Put the process's signal handlers back, whatever a test or the code under test installed."""
    old = {number: signal.getsignal(number) for number in STOPS}
    yield old
    for number, handler in old.items():
        signal.signal(number, handler)


@pytest.fixture
def folder(tmp_path, monkeypatch):
    """One quick job with a writer whose edit passes the check. main() reads it from the current folder."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "answer.txt").write_bytes(FIRST)
    (tmp_path / "src" / "locked.txt").write_bytes(b"read\x0conly\r\nsecond")
    for name, text in {"pack": PACK, "stub": STUB, "check": JOB_CHECK}.items():
        (tmp_path / f"{name}.py").write_text(text)
    job = {
        "root": "src",
        "files": ["answer.txt", "locked.txt"],
        "editable": ["answer.txt"],
        "output": "out",
        "request": "Fix the first label",
        "recipe": "quick",
        "prefetch": "pack.py",
        "check": PY + [str(tmp_path / "check.py")],
        "model": "haiku",
        "budget_usd": 0.1,
        "jobs": 2,
    }
    answers = {
        "read/reader": APPROVE,
        "write/w1": write("ok"),
        "review/w1": APPROVE,
        "challenge/w1": trace("clear"),
    }
    (tmp_path / "job.json").write_text(json.dumps(job))
    (tmp_path / "replies.json").write_text(json.dumps(answers))
    monkeypatch.chdir(tmp_path)
    return types.SimpleNamespace(path=tmp_path, job=job, answers=answers)


def rewrite(folder):
    (folder.path / "job.json").write_text(json.dumps(folder.job))
    (folder.path / "replies.json").write_text(json.dumps(folder.answers))


def dispute(**changes):
    return dict(trace("challenge"), **changes)


def test_adjudication_that_copies_2_0_back_as_2_is_not_a_changed_input():
    files = {"answer.txt": b"ok\nlast"}
    stored = dispute(input=[2.0, 1e3, {"n": 1}])
    reply = dict(trace("rebut"), input=[2, 1000, {"n": 1.0}])
    assert workflow.evidence(reply, files, stored) is True
    assert workflow.evidence(dict(reply, input=stored["input"]), files, dispute(input=[2, 1000, {"n": 1.0}])) is True


def test_expected_1_and_observed_1_0_are_equal_so_a_challenge_status_is_inconsistent():
    files = {"answer.txt": b"ok\nlast"}
    with pytest.raises(ValueError, match="inconsistent challenge verdict"):
        workflow.evidence(dict(trace("challenge"), expected=1, observed=1.0), files)
    assert workflow.evidence(dict(trace("clear"), expected=[1, {"a": 2.0}], observed=[1.0, {"a": 2}]), files)


def test_a_really_changed_input_true_against_1_and_nan_are_still_refused():
    files = {"answer.txt": b"ok\nlast"}
    with pytest.raises(ValueError, match="disputed input changed"):
        workflow.evidence(dict(trace("rebut"), input=[1, 3]), files, dispute())
    # JSON true is not the number 1, though Python counts them equal.
    with pytest.raises(ValueError, match="disputed input changed"):
        workflow.evidence(dict(trace("rebut"), input=[1, True]), files, dispute(input=[1, 1]))
    with pytest.raises(ValueError, match="inconsistent challenge verdict"):
        workflow.evidence(dict(trace("clear"), expected=True, observed=1), files)
    with pytest.raises(ValueError):
        workflow.evidence(dict(trace("clear"), expected=float("nan"), observed=float("nan")), files)


def fits(monkeypatch, tmp_path, originals):
    """Run the size pre-check on these originals and return the payload it measured."""
    seen = []
    monkeypatch.setattr(workflow, "prompt", lambda job, role: [])
    monkeypatch.setattr(workflow, "build_prompt", lambda steps, text: "")
    monkeypatch.setattr(workflow, "packet_text", lambda instruction, payload, body: seen.append(payload) or "")
    job = types.SimpleNamespace(output=tmp_path, waves={"challenge": {"w1": {"instruction": "find a fault"}}})
    run = workflow.Run(job, Decimal("1"))
    run.originals, run.body = originals, ""
    run.challenge_fits()
    return json.loads(seen[0])["proposed_files"]


def test_size_check_counts_lines_at_lf_only(monkeypatch, tmp_path):
    files = fits(monkeypatch, tmp_path, {"a.txt": b"one\x0cstill one\r\ntwo \xe2\x80\xa8 still two\rsame\n", "b.txt": b""})
    assert files == {"a.txt": ["one\x0cstill one", "two \u2028 still two\rsame"], "b.txt": []}


def test_a_file_that_is_not_utf8_stops_with_its_name(monkeypatch, tmp_path):
    with pytest.raises(workflow.Stop, match="notes.txt"):
        fits(monkeypatch, tmp_path, {"notes.txt": "caf\xe9".encode("cp1252")})


def test_challenge_payload_and_citation_use_the_same_lf_lines(folder, capsys):
    # The size check measures what the challenger is sent, and the challenger cites lines of that.
    folder.job["recipe"] = "adversarial"
    folder.answers["challenge/w1"] = dict(trace("clear"), file="locked.txt", line=2, quote="second")
    rewrite(folder)
    code = workflow.main(RUN)
    shown = capsys.readouterr()
    assert (code, json.loads(shown.out)["verdict"]) == (0, "fix"), shown
    packet = (folder.path / "out/challenge/1/packets/w1.md").read_text(encoding="utf-8")
    assert json.dumps(["read\x0conly", "second"]) in packet


@pytest.mark.skipif(not hasattr(signal, "SIGBREAK"), reason="SIGBREAK is a Windows signal")
def test_ctrl_break_stops_a_run_as_ctrl_c_does(handlers):
    signal.signal(signal.SIGBREAK, signal.SIG_DFL)
    workflow.stop_signals()
    assert signal.getsignal(signal.SIGBREAK) is signal.default_int_handler


@pytest.mark.skipif(not hasattr(signal, "SIGBREAK"), reason="SIGBREAK is a Windows signal")
def test_an_ignored_ctrl_break_stays_ignored(handlers):
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    workflow.stop_signals()
    assert signal.getsignal(signal.SIGBREAK) is signal.SIG_IGN


def test_a_failed_plan_write_leaves_no_output_folder_to_block_the_retry(folder, monkeypatch, capsys):
    real = workflow.dump

    def full_disk(path, obj):
        if path.name == "plan.json":
            path.write_bytes(b"{")  # Half written, as a full disk leaves it.
            raise OSError(28, "No space left on device")
        return real(path, obj)

    monkeypatch.setattr(workflow, "dump", full_disk)
    assert workflow.main(RUN) == 2
    assert not (folder.path / "out").exists()
    monkeypatch.setattr(workflow, "dump", real)
    capsys.readouterr()
    assert workflow.main(RUN) == 0  # The same job runs once the disk has room.
    assert json.loads(capsys.readouterr().out)["verdict"] == "fix"


def test_ctrl_c_before_the_run_starts_leaves_no_output_folder(folder, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(workflow, "Run", interrupted)
    try:
        workflow.main(RUN)
    except KeyboardInterrupt:
        pass
    else:
        pytest.fail("the interrupt was swallowed")
    assert not (folder.path / "out").exists()


def test_a_second_ctrl_c_during_the_report_does_not_lose_it(folder, monkeypatch, capsys, handlers):
    real = workflow.dump

    def first(job):
        raise KeyboardInterrupt

    def second(path, obj):
        if path.name == "result.json":
            signal.raise_signal(signal.SIGINT)  # The user presses Ctrl-C again while the report is written.
        return real(path, obj)

    monkeypatch.setattr(workflow, "snapshot", first)
    monkeypatch.setattr(workflow, "dump", second)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        code = workflow.main(RUN)
    except KeyboardInterrupt:
        pytest.fail("the second interrupt escaped finish(): no report and no verdict line")
    assert code == 130
    assert json.loads((folder.path / "out/result.json").read_bytes())["exit"] == 130
    assert (folder.path / "out/SUMMARY.md").is_file()
    assert json.loads(capsys.readouterr().out)["reason"] == "interrupted by the user"
    # Ctrl-C works again once the report is out.
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


class Closed:
    """Standard output whose reader has gone, as in `workflow run ... | head -1`."""

    def write(self, text):
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self):
        raise BrokenPipeError(32, "Broken pipe")


def test_a_closed_stdout_keeps_the_exit_code_of_a_run_that_spent(folder, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdout", Closed())
    code = workflow.main(RUN)
    result = json.loads((folder.path / "out/result.json").read_bytes())
    assert (result["verdict"], result["exit"], result["reported_usd"] > 0) == ("fix", 0, True)
    assert code == 0  # Exit 2 means a bad job where nothing ran.
    assert "Broken pipe" in capsys.readouterr().err


def test_a_report_that_fails_early_keeps_the_exit_code_too(folder, monkeypatch, capsys):
    def stopped(job):
        raise workflow.Stop("Prefetch said no", 6)

    def broken(*args, **kwargs):
        raise ValueError("report arithmetic failed")

    monkeypatch.setattr(workflow, "snapshot", stopped)
    monkeypatch.setattr(workflow.Run, "finish", broken)
    assert workflow.main(RUN) == 6
    assert "report arithmetic failed" in capsys.readouterr().err
