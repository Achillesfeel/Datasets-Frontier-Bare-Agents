"""F081, settled by the owner on 23 December 2026: a drafted check is one bare `def check(m):` and nothing else.
X040: a worker folder whose `.claude` is a link is refused. H057: a witness passes only when it says so."""
import os
import subprocess
import sys

import pytest

import run_tool_worker as tw
import workflow

GOOD = "def check(m):\n    import sys\n    def near(a, b):\n        return abs(a - b) < 1\n    assert near(m['a'].f(1), 2), 'x'"


def test_f081_the_bare_function_is_accepted():
    assert workflow.one_function(GOOD)
    assert workflow.one_function(GOOD + "\n\n# a closing remark\n")


@pytest.mark.parametrize("reply", [
    GOOD + "\n\n_ = sys.exit(0)",
    GOOD + "\nimport sys",
    GOOD + "\ncheck = lambda m: None",
    GOOD + "\ndef _run(check): return 0",
    GOOD + "\ndef check(m): pass",
    GOOD + "\nclass A:\n    sys.exit(0)",
    GOOD + "\nLIMIT = 3",
    "def check(m) -> sys.exit(0):\n    pass",
    "def check(m=sys.exit(0)):\n    pass",
    "def check(m: sys.exit(0)):\n    pass",
    "def check(m, n=1):\n    pass",
    "def check(m, *rest):\n    pass",
    "def check(m):",
    "def check(m):\n    x = '\0'",
    "def check(m):\n    return " + "(" * 5000,
])
def test_f081_anything_beside_it_is_refused(reply):
    assert workflow.one_function(reply) is False


def test_f081_the_prompt_asks_for_exactly_that():
    assert "Put every import and helper inside it" in workflow.ONE_FUNCTION


def link(at, to):
    """A folder link this user may make: a junction on Windows, a symlink elsewhere."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)
    else:
        at.symlink_to(to, target_is_directory=True)


@pytest.mark.parametrize("inside", ["", "skills"])
def test_x040_a_linked_setup_is_refused_before_anything_is_copied_or_paid(tmp_path, monkeypatch, capsys, inside):
    real = tmp_path / "project" / ".claude"
    (real / "skills" / "mine").mkdir(parents=True)
    (real / "settings.json").write_text("{}", encoding="utf-8")
    skill = tmp_path / "helper"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: helper\n---\n", encoding="utf-8")
    prompt = tmp_path / "task.md"
    prompt.write_text("do it", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    if inside:
        (work / ".claude").mkdir()
        link(work / ".claude" / inside, real / inside)
    else:
        link(work / ".claude", real)
    before = sorted(str(p) for p in real.rglob("*"))
    monkeypatch.setattr(tw, "run_all", lambda *a: pytest.fail("a worker was started"))
    monkeypatch.setattr(tw.shutil, "which", lambda name: "claude")
    argv = ["run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1"]
    monkeypatch.setattr(sys, "argv", argv + ["--skill", str(skill)])
    assert tw.main() == 5
    said = capsys.readouterr().err
    # tmp_path is named after this test, so it holds "link": match the refusal's own words beside the path instead
    assert f"{work / '.claude' / inside} is a link" in said
    assert (sorted(str(p) for p in real.rglob("*")), (real / "settings.json").read_text(encoding="utf-8")) == (before, "{}")
    monkeypatch.setattr(tw, "run_all", lambda *a: 0)            # without --skill nothing is written there, so a link is fine
    monkeypatch.setattr(sys, "argv", argv)
    assert tw.main() == 0


@pytest.mark.parametrize("said,code,want", [
    ("checked\nWITNESS: MATCH\n", 1, 1),
    ("WITNESS: MATCH\r\n\r\n", 1, 1),
    ("Traceback (most recent call last):\n  ...\nZeroDivisionError: division by zero\n", 1, "no match line"),
    ("WITNESS: MATCH\nTraceback (most recent call last):\nOSError: disk\n", 1, "no match line"),       # it said so, then crashed
    ("", 1, "no match line"),
    ("", 0, 0),
    ("WITNESS: MATCH\n", 2, 2),
])
def test_h057_a_witness_passes_only_when_it_says_so(tmp_path, said, code, want):
    log = tmp_path / "check.log"
    log.write_bytes(said.encode())
    assert workflow.witnessed(code, log) == want
