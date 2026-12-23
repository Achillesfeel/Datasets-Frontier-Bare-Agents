import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402


def make_run(tmp_path, waves):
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
    job = make_run(tmp_path, {}).job
    text = workflow.prompt(job, "read")
    assert "brief reason" not in text
    assert '"reason":"requirements and risks, or the missing evidence"' in text
    for role in ("write", "review", "repair", "contest"):
        assert "brief reason" in workflow.prompt(job, role)


def test_interrupt_survives_unreadable_receipts(tmp_path, monkeypatch):
    settings = {"model": "stub", "effort": "low", "budget_usd": 0.5, "instruction": ""}
    run = make_run(tmp_path, {"write": {"w1": settings}})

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
    run = make_run(tmp_path, {"review": {"w1": {}}})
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
    run = make_run(tmp_path, {})
    monkeypatch.setattr(workflow, "snapshot", lambda job: ({}, ""))
    text = "## Goal\nIt works\n## Must hold\nIt adds\n## Keep\nThe name" + ending
    run.ask = lambda wave, payloads: {"draft": text}
    code, reason, verdict = run.draft()
    assert (code, verdict) == (0, "draft")
    assert reason == "Draft written. Nothing else ran. " + expected
