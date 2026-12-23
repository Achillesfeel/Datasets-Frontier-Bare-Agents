"""Offline tests for review items C128, C129 and C135 to C138 in flow_io.py. No model and no paid program: every check
here is this Python running a one-line script.
Run with: python -m pytest -q test_review_bare_code_flow_io_14.py
"""
import errno
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flow_io  # noqa: E402

LIVES = 30  # seconds a stand-in check runs when nothing stops it, so a failing run leaves nothing for long


def _job(tmp_path, **over):
    root = tmp_path / "root"
    root.mkdir()
    fields = dict(output=tmp_path / "out", root=root, check=[sys.executable, "-c", "pass"], witness=None,
                  timeout=60, share_check_output=False)
    return SimpleNamespace(**fields | over)


def _half_then(error):
    """A Path.write_bytes that stores half the data and then fails, as a full disk or Ctrl-C does."""
    def write_bytes(self, data):
        with open(self, "wb") as f:
            f.write(data[: len(data) // 2])
        raise error
    return write_bytes


# C128: put() and dump() wrote over the earlier result in place.

def test_c128_put_that_fails_midway_keeps_the_earlier_content(tmp_path, monkeypatch):
    path = tmp_path / "out" / "selected.patch"
    flow_io.put(path, "the earlier patch\n")
    monkeypatch.setattr(Path, "write_bytes", _half_then(OSError(errno.ENOSPC, "No space left on device")))
    with pytest.raises(OSError):
        flow_io.put(path, "a new and longer patch\n" * 4)
    monkeypatch.undo()
    print("PROOF_REACHED_C128_PUT", flush=True)
    assert path.read_bytes() == b"the earlier patch\n", "the earlier content was lost to a write that failed"
    assert [p.name for p in path.parent.iterdir()] == ["selected.patch"], "the failed write left a file behind"


def test_c128_dump_interrupted_midway_leaves_json_that_still_loads(tmp_path, monkeypatch):
    path = tmp_path / "result.json"
    flow_io.dump(path, {"selected": "w1"})
    monkeypatch.setattr(Path, "write_bytes", _half_then(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        flow_io.dump(path, {"selected": "w2", "calls": list(range(50))})
    monkeypatch.undo()
    print("PROOF_REACHED_C128_DUMP", flush=True)
    assert path.read_bytes() == b'{\n  "selected": "w1"\n}\n'
    assert flow_io.load(path) == {"selected": "w1"}
    assert [p.name for p in tmp_path.iterdir()] == ["result.json"]


def test_c128_put_still_replaces_and_creates(tmp_path):
    path = tmp_path / "deep" / "er" / "SUMMARY.md"
    flow_io.put(path, "one\r\ntwo\n")
    assert path.read_bytes() == b"one\r\ntwo\n"  # Bytes as given: no newline translation.
    flow_io.put(path, "short")
    assert path.read_bytes() == b"short"
    assert [p.name for p in path.parent.iterdir()] == ["SUMMARY.md"]


def test_c128_put_waits_out_a_reader_that_holds_the_target_for_a_moment(tmp_path, monkeypatch):
    # On Windows a file another process has open cannot be replaced until that process closes it.
    path = tmp_path / "result.json"
    flow_io.put(path, "old")
    real, calls = os.replace, []

    def held(src, dst):
        calls.append(dst)
        if len(calls) < 3:
            raise PermissionError(errno.EACCES, "Access is denied", str(dst))
        real(src, dst)

    monkeypatch.setattr(flow_io.os, "replace", held)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    print("PROOF_REACHED_C128_HELD", flush=True)
    flow_io.put(path, "new")
    assert path.read_bytes() == b"new" and len(calls) == 3
    # One that never lets go still fails, with the earlier content whole and nothing left beside it.
    monkeypatch.setattr(flow_io.os, "replace", _always_denied)
    with pytest.raises(PermissionError):
        flow_io.put(path, "newer")
    assert path.read_bytes() == b"new" and [p.name for p in tmp_path.iterdir()] == ["result.json"]


def _always_denied(src, dst):
    raise PermissionError(errno.EACCES, "Access is denied", str(dst))


# C129: an edit could carry a control character that the next pack refuses in the patched file.

def _edit(text):
    reply = {"status": "fix", "edits": [{"file": "a.py", "line": 2, "text": text}], "reason": "r"}
    return flow_io.apply_lines({"a.py": b"one\ntwo\nthree\n"}, {"a.py"}, reply)["a.py"]


@pytest.mark.parametrize("char", ["\x0c", "\x1b", "\x7f", "\x01", "\x08", "\x0b", "\x1f", "\x00", "\r"])
def test_c129_edit_text_with_a_control_character_the_file_lacks_is_refused(char):
    print("PROOF_REACHED_C129", flush=True)
    with pytest.raises(ValueError, match="invalid replacement text"):
        _edit(f"tw{char}o")


def test_c129_tab_newline_and_other_text_still_apply():
    assert _edit("\ttwo\n\tand a half") == b"one\n\ttwo\n\tand a half\nthree\n"
    assert _edit("d\u00e9j\u00e0 \u2028 \U0001f600") == "one\nd\u00e9j\u00e0 \u2028 \U0001f600\nthree\n".encode()


def test_c129_an_edit_keeps_a_control_character_its_file_already_has():
    # The packer took the file with its form feed, so a fix to that line may keep it. NUL and CR stay refused.
    originals = {"a.py": b"one\n\x0ctwo\nthree\n"}
    reply = {"status": "fix", "edits": [{"file": "a.py", "line": 2, "text": "\x0cTWO"}], "reason": "r"}
    print("PROOF_REACHED_C129_KEPT", flush=True)
    assert flow_io.apply_lines(originals, {"a.py"}, reply)["a.py"] == b"one\n\x0cTWO\nthree\n"
    reply["edits"][0]["text"] = "\x0cTW\x1bO"
    with pytest.raises(ValueError, match="invalid replacement text"):
        flow_io.apply_lines(originals, {"a.py"}, reply)
    for char in "\x00\r":
        reply["edits"][0]["text"] = f"tw{char}o"
        with pytest.raises(ValueError, match="invalid replacement text"):
            flow_io.apply_lines({"a.py": b"one\r\ntw\x00o\r\n"}, {"a.py"}, reply)


def test_c129_unpaired_surrogate_never_reaches_an_edit(tmp_path):
    """Why the surrogate half of C129 cannot happen: the reply is refused, as a ValueError, when it is parsed."""
    path = tmp_path / "reply.json"
    path.write_text('{"status": "fix", "edits": [{"file": "a.py", "line": 2, "text": "\\ud83d"}], "reason": "r"}', "utf-8")
    with pytest.raises(ValueError):
        flow_io.parse_reply(path)


# C135: a check that could not start left builds/<name>/src behind, so the next try stopped at its mkdir.

def test_c135_a_check_that_cannot_start_leaves_no_build_folder_to_trip_the_retry(tmp_path):
    job = _job(tmp_path, check=["no-such-program-c135"])
    with pytest.raises(OSError):  # workflow.py turns an OSError here into its own "cannot run" stop, so it stays one.
        flow_io.build(job, "baseline", {"a.py": b"x\n", "pkg/b.py": b"y\n"})
    print("PROOF_REACHED_C135", flush=True)
    assert not (job.output / "builds" / "baseline" / "src").exists(), "the copied tree was left behind"
    job.check = [sys.executable, "-c", "pass"]
    assert flow_io.build(job, "baseline", {"a.py": b"x\n", "pkg/b.py": b"y\n"}) == {"check_exit": 0}


def test_c135_a_witness_that_cannot_start_leaves_no_build_folder_and_no_witness_file(tmp_path):
    job = _job(tmp_path, witness=["no-such-program-c135"])
    with pytest.raises(OSError):
        flow_io.build(job, "witness-w1", {"a.py": b"x\n"}, witness={"k": 1})
    print("PROOF_REACHED_C135_WITNESS", flush=True)
    folder = job.output / "builds" / "witness-w1"
    assert not (folder / "src").exists() and not (folder / "witness.json").exists()


# C136: a witness too large for the pipe, given to a command that never reads it, outlived job.timeout on Windows.

def test_c136_timeout_holds_when_the_witness_command_never_reads_a_large_witness(tmp_path, monkeypatch):
    started = []

    class Spy(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            started.append(self)

    monkeypatch.setattr(subprocess, "Popen", Spy)
    job = _job(tmp_path, witness=[sys.executable, "-c", f"import time; time.sleep({LIVES})"], timeout=2)
    result = []
    thread = threading.Thread(
        target=lambda: result.append(flow_io.build(job, "witness-w1", {"a.py": b"x\n"}, witness={"pad": "x" * 2_000_000})),
        daemon=True,
    )
    thread.start()
    thread.join(15)
    hung = thread.is_alive()
    for process in started:  # Free a stuck build, so a failing run leaves nothing behind.
        process.kill()
    thread.join(15)
    print("PROOF_REACHED_C136", flush=True)
    assert not hung, "build() was still waiting 13 s after a 2 s timeout"
    assert result == [{"check_exit": flow_io.TIMED_OUT}]


def test_c136_witness_still_reaches_the_command_whole(tmp_path):
    script = "import json, sys; w = json.load(sys.stdin); print(len(w['pad']), w['note']); sys.exit(1)"
    job = _job(tmp_path, witness=[sys.executable, "-c", script])
    witness = {"pad": "x" * 300_000, "note": "caf\u00e9"}
    assert flow_io.build(job, "witness-w1", {"a.py": b"x\n"}, witness=witness) == {"check_exit": 1}
    log = (job.output / "builds" / "witness-w1" / "check.log").read_bytes()
    assert log.split()[0] == b"300000"
    print("PROOF_REACHED_C136_FILE", flush=True)
    assert not (job.output / "builds" / "witness-w1" / "witness.json").exists(), "the witness file was left behind"
    # The check itself still gets no input.
    job.check = [sys.executable, "-c", "import sys; sys.exit(len(sys.stdin.read()))"]
    assert flow_io.build(job, "plain", {"a.py": b"x\n"}) == {"check_exit": 0}


# C138: Ctrl-C during a check stopped only the command itself, not what it had started.

CHECK = r"""
import subprocess, sys, time
child = "import os, sys, time\nopen(sys.argv[2], 'w').write(str(os.getpid()))\n" \
        "end = time.time() + LIVES\nwhile time.time() < end:\n" \
        "    open(sys.argv[1], 'a').write('tick\\n')\n    time.sleep(0.1)\n"
subprocess.Popen([sys.executable, "-c", child, *sys.argv[1:3]], stdin=subprocess.DEVNULL)
time.sleep(LIVES)
""".replace("LIVES", str(LIVES))


def test_c138_interrupt_during_a_check_stops_the_processes_it_started(tmp_path, monkeypatch):
    ticks, pid = tmp_path / "ticks.txt", tmp_path / "pid.txt"

    class Interrupted(subprocess.Popen):
        def communicate(self, *args, **kwargs):
            end = time.monotonic() + 20
            while not ticks.exists() and time.monotonic() < end:
                time.sleep(0.05)
            raise KeyboardInterrupt  # Ctrl-C once the check's own child is running.

    monkeypatch.setattr(subprocess, "Popen", Interrupted)
    job = _job(tmp_path, check=[sys.executable, "-c", CHECK, str(ticks), str(pid)])
    try:
        with pytest.raises(KeyboardInterrupt):
            flow_io.build(job, "baseline", {"a.py": b"x\n"})
        assert ticks.exists(), "the check's child never got going, so this proves nothing"
        time.sleep(0.5)
        before = ticks.stat().st_size
        time.sleep(1)
        after = ticks.stat().st_size
    finally:
        if pid.exists() and pid.read_text().isdigit():
            try:
                os.kill(int(pid.read_text()), signal.SIGTERM)
            except OSError:
                pass  # Already stopped, which is what the test wants.
    print("PROOF_REACHED_C138", flush=True)
    assert after == before, "a process the check started still runs after the interrupt"


# C137: an interrupt or an error between stop_tree's freeze pass and its kill pass left the check's processes frozen.

def _posix_stop(monkeypatch, tables):
    """Run stop_tree's POSIX path on any system: signals are recorded, not sent, and the process table is `tables`."""
    sent, process = [], SimpleNamespace(pid=4242, returncode=None, kill=lambda: sent.append((4242, "kill")))
    tables = iter(tables)

    def parents():
        table = next(tables)
        if isinstance(table, BaseException):
            raise table
        return table

    monkeypatch.setattr(flow_io, "os", SimpleNamespace(name="posix", kill=lambda pid, sig: sent.append((pid, sig))))
    monkeypatch.setattr(flow_io, "signal", SimpleNamespace(SIGSTOP="stop", SIGKILL="kill9"))
    monkeypatch.setattr(flow_io, "parents", parents)
    return sent, process


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError("ps failed")])
def test_c137_stop_tree_cut_short_still_kills_what_it_froze(monkeypatch, error):
    sent, process = _posix_stop(monkeypatch, [{100: 4242, 7: 1}, error])
    with pytest.raises(type(error)):
        flow_io.stop_tree(process, None)
    print("PROOF_REACHED_C137", flush=True)
    assert [pid for pid, sig in sent if sig == "stop"] == [4242, 100]
    assert {(4242, "kill9"), (100, "kill9"), (4242, "kill")} <= set(sent), "a frozen process was never killed"


def test_c137_stop_tree_uncut_freezes_then_kills_every_level(monkeypatch):
    sent, process = _posix_stop(monkeypatch, [{100: 4242, 7: 1}, {100: 4242, 101: 100, 7: 1}, {100: 4242, 101: 100}])
    flow_io.stop_tree(process, None)
    assert sent == [(4242, "stop"), (100, "stop"), (101, "stop"), (4242, "kill9"), (100, "kill9"), (101, "kill9"), (4242, "kill")]
