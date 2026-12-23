"""Proofs for the review of test_waves.py (C284-C288): each wave test here is run against the launcher with the
fault it guards planted in a copy held in memory, and has to go red for that fault and for nothing else.

No claude call and no edit on disk: the copy is run_tool_worker.py's text with one or two lines swapped.
"""
import importlib.util
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_waves as wv  # noqa: E402

LAUNCHER = HERE / "run_tool_worker.py"


def planted(*swaps):
    """The launcher with each (old, new) swapped in. A line that is gone or twice there fails here, by name,
    so a proof never runs on an unchanged launcher."""
    src = LAUNCHER.read_text(encoding="utf-8")
    for old, new in swaps:
        assert src.count(old) == 1, f"run_tool_worker.py has this line {src.count(old)} times, not once: {old!r}"
        src = src.replace(old, new)
    module = importlib.util.module_from_spec(importlib.util.spec_from_file_location("run_tool_worker_planted", LAUNCHER))
    exec(compile(src, str(LAUNCHER), "exec"), module.__dict__)
    return module


def run(case, name, launcher=None):
    """Run one test of test_waves, on a planted launcher when one is given."""
    result = unittest.TestResult()
    with mock.patch.object(wv, "tw", launcher or wv.tw):
        case(name).run(result)
    return result


def told(result):
    return "\n".join(text for _, text in result.failures + result.errors)


class Proofs(unittest.TestCase):
    def red_with(self, result, words):
        """One failed assertion that says words: not an error, and not some other assertion."""
        self.assertEqual((len(result.failures), len(result.errors)), (1, 0), told(result))
        self.assertIn(words, told(result))

    # C284
    def test_a_second_clock_reading_in_a_worker_thread_is_not_a_stagger_fault(self):
        again = planted(("            r = run_one(cmd, folder, template, a.timeout)\n",
                         "            r = run_one(cmd, folder, template, a.timeout)\n"
                         "            time.monotonic()\n"))
        result = run(wv.Control, "test_stagger_from_the_control_file", again)
        self.assertTrue(result.wasSuccessful(), told(result))

    def test_a_stagger_counted_from_the_scheduler_instead_of_the_real_start_is_caught(self):
        early = planted(("            running[folder] = last_start[0] = time.monotonic()\n",
                         "            running[folder] = time.monotonic()\n"),
                        ("                            t.start()\n",
                         "                            t.start()\n"
                         "                            last_start[0] = time.monotonic()\n"),
                        ("(len(busy) > len(running) or time.monotonic() - last_start[0] < live[\"stagger\"])",
                         "(time.monotonic() - last_start[0] < live[\"stagger\"])"))
        self.red_with(run(wv.Control, "test_stagger_from_the_control_file", early), "all(g >= 0.4")

    # C285
    def test_an_ignored_pause_is_reported_as_w1_started_during_the_pause(self):
        deaf = planted(('        if live["pause"] or len(busy) >= live["jobs"]:\n',
                        '        if len(busy) >= live["jobs"]:\n'))
        result = run(wv.Control, "test_pause_starts_nothing_new_and_lets_running_workers_finish", deaf)
        self.red_with(result, "w1 started during the pause")
        left = [t.name for t in threading.enumerate() if t.name == "resume-later"]
        self.assertEqual(left, [], "the resume thread outlived its test and its temp folder")

    # C286
    def test_a_bad_control_read_that_resets_a_widened_wave_is_caught(self):
        reset = planted(('        warn_once(f"control file {path}: not readable as JSON ({exc}){keep}")\n',
                         '        warn_once(f"control file {path}: not readable as JSON ({exc}){keep}")\n'
                         '        live["jobs"] = 1\n'))
        self.red_with(run(wv.Control, "test_bad_json_is_one_warning_and_changes_nothing", reset), "1 != 2")

    # C287
    def test_a_jobs_change_that_is_announced_but_not_applied_is_caught(self):
        unused = planted(('        if live["pause"] or len(busy) >= live["jobs"]:\n',
                          '        if live["pause"] or len(busy) >= a.jobs:\n'))
        result = run(wv.Control, "test_bad_values_are_one_warning_each_and_good_ones_apply", unused)
        self.red_with(result, "1 != 2")

    # C288
    def test_a_grandchild_that_never_starts_is_named_as_the_cause(self):
        quiet = wv.STAND_IN.replace('if mode == "tree":', 'if mode == "tree":\n    mode = "no grandchild"\n'
                                    'if mode == "never":', 1)
        self.assertNotEqual(quiet, wv.STAND_IN)
        asked = []
        real = wv.Wave.launch

        def launch(case, dirs, *extra, **kw):
            asked.append(extra)
            return real(case, dirs, *extra, **kw)

        with mock.patch.object(wv, "STAND_IN", quiet), mock.patch.object(wv.Wave, "launch", launch), \
                mock.patch.object(wv, "wait_for", lambda cond, seconds=10.0: False):   # no 10 s wait for a tick
            result = run(wv.TreeKill, "test_interrupt_kills_the_grandchild")
        self.red_with(result, "the grandchild never started")
        self.assertIn("--timeout", asked[0], "a missed interrupt could hang the run")


if __name__ == "__main__":
    unittest.main()
