"""Findings first closed by design, then re-opened: the fault can happen, so it is closed."""
import pytest

import workflow


@pytest.mark.parametrize("mark", ["?", "\uff1f", "\u061f", "\u037e", "\u203d", "?!", "?."])
def test_h050_every_question_mark_marks_a_guess(mark):
    text = f"## Goal\nDone.\n## Must hold\nRefunds are charged the fee{mark}\n## Keep\nTotals.\n"
    assert workflow.guess_lines(text) == [f"Refunds are charged the fee{mark}"]


@pytest.mark.parametrize("log", [
    b"check.sh: line 2: python: command not found\n",       # bash, macOS and Linux
    b"check.sh: 2: python: not found\n",                     # dash, Ubuntu's sh
    b"zsh:1: command not found: python\n",
])
def test_x054_a_posix_shell_that_found_no_command_stops_the_run(log, tmp_path):
    path = tmp_path / "check.log"
    path.write_bytes(log)
    assert workflow.cannot_run(1, path, ["bash", "check.sh"])
    assert not workflow.cannot_run(0, path, ["bash", "check.sh"])
    assert not workflow.cannot_run(1, path, ["python", "check.py"])     # Python was started: a child's message is a result
    path.write_bytes(b"AssertionError: expected 'x: command not found'\n")
    assert not workflow.cannot_run(1, path, ["bash", "check.sh"])
