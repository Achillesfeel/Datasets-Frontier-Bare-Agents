"""Offline tests for review items C047 and C048 in examples/prepare.py.

Behavioural: each runs a copy of prepare.py as a child process. No model, no network.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
EXAMPLES = HERE.parent / "examples"


def _copy(tmp_path):
    """Give the test its own examples folder so a template file can go missing."""
    examples = tmp_path / "kit" / "examples"
    examples.mkdir(parents=True)
    shutil.copyfile(EXAMPLES / "prepare.py", examples / "prepare.py")
    shutil.copytree(EXAMPLES / "paging", examples / "paging")
    prefetch = tmp_path / "job_packet.py"
    prefetch.write_text("", encoding="utf-8")
    return examples, prefetch


def _run(examples, prefetch, dest, *more, encoding=None):
    env = dict(os.environ)
    env.pop("PYTHONUTF8", None)
    if encoding:
        env["PYTHONIOENCODING"] = encoding
    return subprocess.run(
        [sys.executable, "-B", str(examples / "prepare.py"), "paging", str(dest),
         "--prefetch", str(prefetch), *more],
        capture_output=True, env=env, timeout=60)


def test_c047_failed_first_run_leaves_no_folder_to_block_the_rerun(tmp_path):
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "job"
    hidden = tmp_path / "check.py.away"
    (examples / "paging" / "check.py").rename(hidden)  # Copied after src/, so src/ is already there.
    first = _run(examples, prefetch, dest)
    assert first.returncode != 0
    assert b"FileNotFoundError" in first.stderr  # The cause still reaches the user.
    hidden.rename(examples / "paging" / "check.py")
    second = _run(examples, prefetch, dest)
    print("PROOF_REACHED", flush=True)
    assert not (first.returncode and second.returncode), second.stderr.decode(errors="replace")
    assert (dest / "JOB.json").is_file()
    assert (dest / "src" / "pages.py").is_file()


def test_c047_refusal_keeps_a_folder_that_was_already_there(tmp_path):
    # Guard on the fix: the cleanup must never reach a folder this run did not make.
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "job"
    dest.mkdir()
    (dest / "mine.txt").write_text("keep", encoding="utf-8")
    done = _run(examples, prefetch, dest)
    assert done.returncode == 2
    assert b"Choose a new directory" in done.stderr
    assert (dest / "mine.txt").read_text(encoding="utf-8") == "keep"


def test_c048_path_outside_the_stdout_code_page_still_exits_zero(tmp_path):
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "\u0440\u0430\u0431\u043e\u0442\u0430"  # Cyrillic: not in cp1252.
    done = _run(examples, prefetch, dest, encoding="cp1252:strict")
    assert (dest / "JOB.json").is_file()  # The job was complete before the print.
    print("PROOF_REACHED", flush=True)
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert b"UnicodeEncodeError" not in done.stderr
    assert done.stdout.decode("cp1252").strip() == str(dest / "JOB.json").encode(
        "cp1252", "backslashreplace").decode("cp1252")


def test_c048_encodable_path_prints_unchanged(tmp_path):
    # Guard on the fix: a name the code page holds must come out as before.
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "caf\u00e9"
    done = _run(examples, prefetch, dest, encoding="cp1252:strict")
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert done.stdout.decode("cp1252").strip() == str(dest / "JOB.json")
