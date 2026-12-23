"""Checks on test_workflow.py's own harness. Offline, and no workflow is launched."""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_workflow  # noqa: E402


def case(name):
    return test_workflow.Workflow(name)


def test_temp_tree_is_not_made_beside_the_shipped_scripts():
    """C289: a read-only install failed every setUp, and a killed run left tmp folders in the skill."""
    test = case("test_no_implicit_spend")
    test.setUp()
    try:
        assert HERE not in test.base.resolve().parents
        assert test.base.resolve() == test.base  # workflow.py compares resolved paths, so no 8.3 short name
    finally:
        test.doCleanups()


def faults_seen(name, helper):
    """Run one failure loop with every case failing, and return the stub answers each case used."""
    test, seen = case(name), []

    def fail(*args):
        seen.append(dict(test.answers))
        raise test.failureException("planted")

    setattr(test, helper, fail)
    result = unittest.TestResult()
    test.run(result)
    assert len(result.failures) == len(seen) > 1 and not result.errors
    return test, seen


def test_a_failed_brief_case_does_not_leak_its_fault_into_the_next():
    """C299: the restore sat after the assertions, so one red case left its fault in every later one."""
    _, seen = faults_seen("test_brief_failures_leave_no_draft", "brief")
    assert [sorted(k for k in ("limit", "missing", "cost") if k in a) for a in seen] == [
        ["limit"], ["missing"], [], ["cost"]]
    assert [a.get("brief/draft") == " \n" for a in seen] == [False, False, True, False]


def test_a_failed_check_case_does_not_leak_its_fault_into_the_next():
    """C299: the same loop shape in the check drafts."""
    test, seen = faults_seen("test_check_failures_leave_no_draft", "draft_check")
    assert [sorted(k for k in ("limit", "missing", "cost") if k in a) for a in seen] == [
        ["limit"], ["missing"], [], [], [], ["cost"]]
    assert seen[-1].get("check/draft") == seen[0].get("check/draft")
