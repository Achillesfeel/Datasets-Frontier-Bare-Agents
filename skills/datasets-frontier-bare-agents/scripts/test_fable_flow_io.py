"""Offline tests for flow_io.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_flow_io.py
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow_io  # noqa: E402


# Offline test for a check command that removes or replaces a candidate file.
def test_f019_removed_file_is_reported_as_changed(tmp_path):
    scripts = {
        "deleted": "import os; os.remove('a.txt')",
        "directory": "import os; os.remove('a.txt'); os.mkdir('a.txt')",
    }
    for name, script in scripts.items():
        job = SimpleNamespace(
            root=tmp_path,
            output=tmp_path.resolve(),
            check=[sys.executable, "-c", script],
            witness=None,
            timeout=60,
            share_check_output=False,
        )
        with pytest.raises(ValueError, match=r"file changed: a\.txt"):
            flow_io.build(job, name, {"a.txt": b"hello\n"})


# Offline test: a non-string file name in an edit is rejected like any other invalid edit.
def test_f020_non_string_file_name_is_value_error():
    originals = {"a.py": b"one\ntwo\n"}
    for editable in ({"a.py"}, {"a.py": True}):
        for name in (["a.py"], {"path": "a.py"}):
            reply = {
                "status": "fix",
                "edits": [{"file": name, "line": 1, "text": "x"}],
                "reason": "change one line",
            }
            with pytest.raises(ValueError, match="edit outside editable paths"):
                flow_io.apply_lines(originals, editable, reply)

        reply = {
            "status": "fix",
            "edits": [{"file": "a.py", "line": 1, "text": "x"}],
            "reason": "change one line",
        }
        assert flow_io.apply_lines(originals, editable, reply) == {"a.py": b"x\ntwo\n"}


def test_f022_patch_splits_only_on_lf():
    head = "--- a/f.py\n+++ b/f.py\n@@ -1,2 +1,2 @@\n"
    marker = "\n\\ No newline at end of file\n"
    for sep in ("\x0c", "\r", "\x85", "\u2028"):
        for first in (f"a{sep}\n", f"a{sep}x\n"):
            before = {"f.py": (first + "b\n").encode("utf-8")}
            after = {"f.py": (first + "c\n").encode("utf-8")}
            assert flow_io.patch(before, after) == head + " " + first + "-b\n+c\n"

            # A real missing final LF still gets its marker, and only there.
            before = {"f.py": (first + "b").encode("utf-8")}
            after = {"f.py": (first + "c").encode("utf-8")}
            assert flow_io.patch(before, after) == head + " " + first + "-b" + marker + "+c" + marker


# Offline test for the environment that build() gives to the user's check.
def test_f023_check_keeps_profile_and_cache_locations(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    names = ["HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "XDG_CACHE_HOME"]
    expected = {name: str(root / name.lower()) for name in names}
    for name, value in expected.items():
        monkeypatch.setenv(name, value)
    secrets = ["ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"]
    for name in secrets:
        monkeypatch.setenv(name, "dummy-secret")
    code = "import json, os; print(json.dumps(dict(os.environ)))"
    job = SimpleNamespace(
        root=tmp_path,
        output=root / "out",
        check=[sys.executable, "-I", "-c", code],
        witness=None,
        timeout=60,
        share_check_output=False,
    )

    feedback = flow_io.build(job, "candidate", {"a.txt": b"hello\n"})

    assert feedback == {"check_exit": 0}
    log = job.output / "builds" / "candidate" / "check.log"
    seen = json.loads(log.read_text("utf-8"))
    assert {name: seen.get(name) for name in names} == expected
    assert not set(secrets) & set(seen)
