"""Review slice 25 of workflow.py: C323, C333, C338, C339, C340, C341. Offline: Python fixtures only, no model."""

import json
import signal
import sys
import types
from decimal import Decimal

import pytest

import test_workflow as base
import workflow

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
    (tmp_path / "src" / "answer.txt").write_bytes(base.FIRST)
    (tmp_path / "src" / "locked.txt").write_bytes(b"read\x0conly\r\nsecond")
    for name, text in {"pack": base.PACK, "stub": base.STUB, "check": base.CHECK}.items():
        (tmp_path / f"{name}.py").write_text(text)
    job = {
        "root": "src",
        "files": ["answer.txt", "locked.txt"],
        "editable": ["answer.txt"],
        "output": "out",
        "request": "Fix the first label",
        "recipe": "quick",
        "prefetch": "pack.py",
        "check": base.PY + [str(tmp_path / "check.py")],
        "model": "haiku",
        "budget_usd": 0.1,
        "jobs": 2,
    }
    answers = {
        "read/reader": base.APPROVE,
        "write/w1": base.write("ok"),
        "review/w1": base.APPROVE,
        "challenge/w1": base.trace("clear"),
    }
    (tmp_path / "job.json").write_text(json.dumps(job))
    (tmp_path / "replies.json").write_text(json.dumps(answers))
    monkeypatch.chdir(tmp_path)
    return types.SimpleNamespace(path=tmp_path, job=job, answers=answers)


def rewrite(folder):
    (folder.path / "job.json").write_text(json.dumps(folder.job))
    (folder.path / "replies.json").write_text(json.dumps(folder.answers))


# C323


def dispute(**changes):
    return dict(base.trace("challenge"), **changes)


def test_c323_adjudication_that_copies_2_0_back_as_2_is_not_a_changed_input():
    files = {"answer.txt": b"ok\nlast"}
    stored = dispute(input=[2.0, 1e3, {"n": 1}])
    reply = dict(base.trace("rebut"), input=[2, 1000, {"n": 1.0}])
    assert workflow.evidence(reply, files, stored) is True
    assert workflow.evidence(dict(reply, input=stored["input"]), files, dispute(input=[2, 1000, {"n": 1.0}])) is True


def test_c323_expected_1_and_observed_1_0_are_equal_so_a_challenge_status_is_inconsistent():
    files = {"answer.txt": b"ok\nlast"}
    with pytest.raises(ValueError, match="inconsistent challenge verdict"):
        workflow.evidence(dict(base.trace("challenge"), expected=1, observed=1.0), files)
    assert workflow.evidence(dict(base.trace("clear"), expected=[1, {"a": 2.0}], observed=[1.0, {"a": 2}]), files)


def test_c323_a_really_changed_input_true_against_1_and_nan_are_still_refused():
    files = {"answer.txt": b"ok\nlast"}
    with pytest.raises(ValueError, match="disputed input changed"):
        workflow.evidence(dict(base.trace("rebut"), input=[1, 3]), files, dispute())
    # JSON true is not the number 1, though Python counts them equal.
    with pytest.raises(ValueError, match="disputed input changed"):
        workflow.evidence(dict(base.trace("rebut"), input=[1, True]), files, dispute(input=[1, 1]))
    with pytest.raises(ValueError, match="inconsistent challenge verdict"):
        workflow.evidence(dict(base.trace("clear"), expected=True, observed=1), files)
    with pytest.raises(ValueError):
        workflow.evidence(dict(base.trace("clear"), expected=float("nan"), observed=float("nan")), files)


# C333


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


def test_c333_size_check_counts_lines_at_lf_only(monkeypatch, tmp_path):
    files = fits(monkeypatch, tmp_path, {"a.txt": b"one\x0cstill one\r\ntwo \xe2\x80\xa8 still two\rsame\n", "b.txt": b""})
    assert files == {"a.txt": ["one\x0cstill one", "two \u2028 still two\rsame"], "b.txt": []}


def test_c333_a_file_that_is_not_utf8_stops_with_its_name(monkeypatch, tmp_path):
    with pytest.raises(workflow.Stop, match="notes.txt"):
        fits(monkeypatch, tmp_path, {"notes.txt": "caf\xe9".encode("cp1252")})


def test_c333_challenge_payload_and_citation_use_the_same_lf_lines(folder, capsys):
    # The size check measures what the challenger is sent, and the challenger cites lines of that.
    folder.job["recipe"] = "adversarial"
    folder.answers["challenge/w1"] = dict(base.trace("clear"), file="locked.txt", line=2, quote="second")
    rewrite(folder)
    code = workflow.main(RUN)
    shown = capsys.readouterr()
    assert (code, json.loads(shown.out)["verdict"]) == (0, "fix"), shown
    packet = (folder.path / "out/challenge/1/packets/w1.md").read_text(encoding="utf-8")
    assert json.dumps(["read\x0conly", "second"]) in packet


# C338


@pytest.mark.skipif(not hasattr(signal, "SIGBREAK"), reason="SIGBREAK is a Windows signal")
def test_c338_ctrl_break_stops_a_run_as_ctrl_c_does(handlers):
    signal.signal(signal.SIGBREAK, signal.SIG_DFL)
    workflow.stop_signals()
    assert signal.getsignal(signal.SIGBREAK) is signal.default_int_handler


@pytest.mark.skipif(not hasattr(signal, "SIGBREAK"), reason="SIGBREAK is a Windows signal")
def test_c338_an_ignored_ctrl_break_stays_ignored(handlers):
    signal.signal(signal.SIGBREAK, signal.SIG_IGN)
    workflow.stop_signals()
    assert signal.getsignal(signal.SIGBREAK) is signal.SIG_IGN


# C339


def test_c339_a_failed_plan_write_leaves_no_output_folder_to_block_the_retry(folder, monkeypatch, capsys):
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


def test_c339_ctrl_c_before_the_run_starts_leaves_no_output_folder(folder, monkeypatch):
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


# C340


def test_c340_a_second_ctrl_c_during_the_report_does_not_lose_it(folder, monkeypatch, capsys, handlers):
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


# C341


class Closed:
    """Standard output whose reader has gone, as in `workflow run ... | head -1`."""

    def write(self, text):
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self):
        raise BrokenPipeError(32, "Broken pipe")


def test_c341_a_closed_stdout_keeps_the_exit_code_of_a_run_that_spent(folder, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdout", Closed())
    code = workflow.main(RUN)
    result = json.loads((folder.path / "out/result.json").read_bytes())
    assert (result["verdict"], result["exit"], result["reported_usd"] > 0) == ("fix", 0, True)
    assert code == 0  # Exit 2 means a bad job where nothing ran.
    assert "Broken pipe" in capsys.readouterr().err


def test_c341_a_report_that_fails_early_keeps_the_exit_code_too(folder, monkeypatch, capsys):
    def stopped(job):
        raise workflow.Stop("Prefetch said no", 6)

    def broken(*args, **kwargs):
        raise ValueError("report arithmetic failed")

    monkeypatch.setattr(workflow, "snapshot", stopped)
    monkeypatch.setattr(workflow.Run, "finish", broken)
    assert workflow.main(RUN) == 6
    assert "report arithmetic failed" in capsys.readouterr().err
