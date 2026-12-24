"""Tests for synthesis_check.py. Offline."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

import synthesis_check
from synthesis_check import check

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


def test_error_message_not_escaped_twice(tmp_path, monkeypatch, capsys):
    exc = OSError(2, "No such file or directory", r"C:\data\FINDERS.json")

    def fake_load(path):
        raise exc

    monkeypatch.setattr(synthesis_check, "load", fake_load)
    with pytest.raises(SystemExit) as stopped:
        synthesis_check.main([str(tmp_path / "FINDERS.json"), str(tmp_path / "SYNTHESIS.json")])
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    # The message is shown as Python wrote it: no extra quotes around it,
    # and no second round of backslash escaping.
    assert f"error: {exc}" in err
    assert "\\" * 4 not in err
    assert not err.rstrip().endswith('"')


EVIDENCE = {"path": "C:/work/a.txt", "line": 8, "says": "closed"}
FINDER = dict(EVIDENCE, id=0)
CLAIM = dict(EVIDENCE, row="0", claim="The gate is closed.")


class EvidenceTests(unittest.TestCase):
    def test_matching_ids_and_windows_paths_on_every_platform(self):
        for path in (r"c:\WORK\.\a.txt", "C:/work/temp/../A.txt", "c:/work//a.txt"):
            with self.subTest(path=path):
                self.assertEqual(check([FINDER], [dict(CLAIM, path=path, line="8")]), [])
        source = dict(FINDER, path=r"\\share\team\a.txt", id="1")
        claim = dict(CLAIM, path="//SHARE/team/a.txt", row=1)
        self.assertEqual(check([source], [claim]), [])

    def test_prose_can_reverse_the_meaning_undetected(self):
        misleading = dict(CLAIM, claim="The gate is open.")
        self.assertEqual(check([FINDER], [misleading]), [])

    def test_contradictions_include_case_and_spacing(self):
        claims = [dict(CLAIM, says=s) for s in ("open", "Closed", "closed ")]
        issues = check([FINDER], claims)
        self.assertEqual(len(issues), 3)
        self.assertTrue(all("CONTRADICTS" in issue for issue in issues))

    def test_omitted_finder_can_disagree(self):
        other = dict(FINDER, id=1, path=r"c:\WORK\a.txt", says="open")
        self.assertIn("FINDERS DISAGREE", check([FINDER, other], [CLAIM])[0])
        for change in ({"line": 9}, {"path": "D:/work/a.txt"}, {"says": "closed"}):
            self.assertEqual(check([FINDER, other | change], [CLAIM]), [])

    def test_distinct_row_failures_and_changed_locations(self):
        claims = [
            dict(EVIDENCE, claim="Uncited"),
            dict(CLAIM, row=None),
            dict(CLAIM, row="001"),
            dict(CLAIM, path="D:/work/a.txt"),
            dict(CLAIM, line=7),
        ]
        issues = check([FINDER], claims)
        expected = ["NO ROW", "NO ROW", "UNKNOWN ROW 001", "WRONG PLACE 0", "WRONG PLACE 0"]
        self.assertEqual([issue.split(" in ")[0] for issue in issues], expected)

    def test_missing_values_never_match_even_if_both_are_missing(self):
        for key in EVIDENCE:
            for value in (None, "None", "  ", ""):
                with self.subTest(key=key, value=value):
                    missing = {key: value}
                    issues = check([FINDER | missing], [CLAIM | missing])
                    self.assertEqual(len(issues), 2)
                    self.assertTrue(all("MISSING VALUE" in i and key in i for i in issues))
            omitted = {k: v for k, v in CLAIM.items() if k != key}
            self.assertIn("MISSING VALUE", check([FINDER], [omitted])[0])


class CommandTests(unittest.TestCase):
    def invoke(self, *inputs):
        with tempfile.TemporaryDirectory() as tmp:
            files = {}
            for n, data in enumerate(inputs):
                path = Path(tmp) / f"{n}.json"
                files[path] = data if isinstance(data, bytes) else json.dumps(data).encode()
                path.write_bytes(files[path])
            result = subprocess.run(
                [sys.executable, "-I", "-B", SCRIPTS / "synthesis_check.py", *files],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
                cwd=tmp,
            )
            self.assertEqual({p: p.read_bytes() for p in Path(tmp).iterdir()}, files)
            self.assertNotIn("Traceback", result.stderr)
            return result

    def test_clean_and_planted_contradiction(self):
        clean = self.invoke([FINDER], [CLAIM])
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertIn("Read each claim", clean.stdout)
        result = self.invoke([FINDER], [dict(CLAIM, says="open")])
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("CONTRADICTS", result.stdout)

    def test_invalid_inputs(self):
        for args in (
            (),
            ([FINDER],),
            ([FINDER], []),
            ([FINDER, dict(FINDER, id="0")], [CLAIM]),
            # Valid JSON but for one byte inside a string, so only strict UTF-8 decoding can refuse it.
            (json.dumps([FINDER]).encode().replace(b"closed", b"clos\xffd"), [CLAIM]),
            ([FINDER], b"["),
            ([FINDER], b'[{"claim":"a","claim":"b"}]'),
            ([FINDER], {}),
            ([None], [CLAIM]),
            ([EVIDENCE], [CLAIM]),
            ([FINDER], [dict(CLAIM, line=True)]),
            ([FINDER], [dict(CLAIM, line=-1)]),
            ([FINDER], [dict(CLAIM, path=[])]),
            ([FINDER], [dict(CLAIM, says={})]),
            ([FINDER], [dict(CLAIM, claim="")]),
        ):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertFalse(result.stdout)
