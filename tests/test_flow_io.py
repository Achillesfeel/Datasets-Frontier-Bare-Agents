"""Tests for flow_io.py. Offline."""
import contextlib
import errno
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import flow_io


def _edit(raw, line, text):
    reply = {"status": "fix", "edits": [{"file": "a.py", "line": line, "text": text}], "reason": "r"}
    return flow_io.apply_lines({"a.py": raw}, {"a.py"}, reply)["a.py"]


def test_lines_split_on_lf_only():
    # Counted by LF: 1 one, 2 form feed, 3 three, 4 holds U+2028, 5 holds a lone CR, 6 six.
    raw = b"one\n\x0c\nthree\nfour \xe2\x80\xa8 still four\nfive\rstill five\nsix\n"
    # The edit must land on LF line 6, not on a line shifted by the earlier separators.
    assert _edit(raw, 6, "SIX") == raw.replace(b"six", b"SIX")
    # Line 3 sits after the form feed; everything else stays byte for byte.
    assert _edit(raw, 3, "THREE") == raw.replace(b"three", b"THREE")
    # CRLF endings are kept.
    assert _edit(b"a\r\n\x0c\r\nc\r\n", 3, "C") == b"a\r\n\x0c\r\nC\r\n"
    # A CR-only file is one line, as in the packet.
    assert _edit(b"a\rb\rc\r", 1, "x") == b"x\r"
    with pytest.raises(ValueError, match="line outside"):
        _edit(b"a\rb\rc\r", 2, "x")


CHECK = """
import os, subprocess, sys, time
subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])
while not os.path.exists(sys.argv[2]):
    time.sleep(0.02)
time.sleep(20)
"""


# The worker ends by itself after 20 s, so the unfixed code does not leave it behind for good.
WORKER = """
import sys, time
for _ in range(200):
    with open(sys.argv[1], "a") as f:
        f.write("x")
    time.sleep(0.1)
"""


def test_timeout_stops_tree(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    check, worker, beat = tmp_path / "check.py", tmp_path / "worker.py", tmp_path / "beat"
    check.write_text(CHECK, "utf-8")
    worker.write_text(WORKER, "utf-8")
    # A short timeout keeps the test cheap. Only a PC too busy to start the worker inside it pays for a longer one.
    for timeout in (1, 4, 15):
        job = types.SimpleNamespace(
            root=tmp_path,
            output=tmp_path / "out",
            check=[sys.executable, str(check), str(worker), str(beat)],
            witness=None,
            timeout=timeout,
            share_check_output=False,
        )
        # The unfixed code raises subprocess.TimeoutExpired here and returns no check_exit.
        feedback = flow_io.build(job, f"a{timeout}", {"x.txt": b"x\n"})
        assert feedback == {"check_exit": "timeout"}
        if beat.exists():
            break
    assert beat.exists(), "the worker never started, so the test proved nothing"
    time.sleep(0.3)   # a write that was under way when the tree was stopped
    size = beat.stat().st_size
    time.sleep(0.7)   # seven more writes from a worker that survived
    assert beat.stat().st_size == size, "the worker outlived the timed-out check"


# Offline test for a check command that removes or replaces a candidate file.
def test_removed_file_is_reported_as_changed(tmp_path):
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
def test_non_string_file_name_is_value_error():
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


def test_patch_splits_only_on_lf():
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
def test_check_keeps_profile_and_cache_locations(tmp_path, monkeypatch):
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


def test_unresolved_root_is_not_a_change(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.txt").write_bytes(b"x\n")
    monkeypatch.chdir(tmp_path)
    rel = Path("proj")  # not fully resolved, like a root under a link or mapped drive
    # Nothing changed, so this must not raise.
    flow_io.verify(rel, {"sub/a.txt": b"x\n"})
    # Real changes and indirect names below the root are still refused.
    with pytest.raises(ValueError, match="file changed"):
        flow_io.verify(rel, {"sub/a.txt": b"y\n"})
    with pytest.raises(ValueError, match="reached through a symlink"):
        flow_io.verify(rel, {"sub/../sub/a.txt": b"x\n"})
    with pytest.raises(ValueError, match="file changed"):
        flow_io.verify(rel, {"sub/missing.txt": b"x\n"})


def test_prefetch_failure_names_exit_code_and_log_path(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    for code in (1, 2):
        script = tmp_path / f"fake_prefetch_{code}.py"
        script.write_text(f"import sys\nprint('boom')\nsys.exit({code})\n", encoding="utf-8")
        out = tmp_path / f"out{code}"
        job = types.SimpleNamespace(output=out, files=["a.txt"], prefetch=script, root=root)
        with pytest.raises(ValueError) as caught:
            flow_io.snapshot(job)
        message = str(caught.value)
        assert (out / "prefetch.log").is_file()
        assert str(out / "prefetch.log") in message
        assert f"exit {code}" in message


def test_unresolved_root_is_not_file_changed(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (real / "label.txt").write_bytes(b"same\n")
    root = tmp_path / "link"
    try:
        root.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        # No right to create links here (Windows): a relative root is unresolved in the same way.
        monkeypatch.chdir(tmp_path)
        root = Path("real")
    # Nothing changed, so an unresolved root must not be reported as a changed file.
    flow_io.verify(root, {"label.txt": b"same\n"})
    # A real byte mismatch is still refused with the same message.
    with pytest.raises(ValueError, match="file changed: label.txt"):
        flow_io.verify(root, {"label.txt": b"other\n"})


def test_a_unicode_separator_is_part_of_its_line():
    """Prefetch numbers lines by LF only, so a worker sees the separator inside line 1 and its text replaces all of it."""
    for sep in ("\u2028", "\u2029", "\x85", "\x0c"):
        originals = {"a.txt": f"one{sep}two\nthree\n".encode("utf-8")}
        reply = {"status": "fix", "reason": "r", "edits": [{"file": "a.txt", "line": 1, "text": f"ONE{sep}two"}]}
        assert flow_io.apply_lines(originals, {"a.txt"}, reply)["a.txt"].decode("utf-8") == f"ONE{sep}two\nthree\n"
        reply["edits"][0]["line"] = 2
        reply["edits"][0]["text"] = "A\nB"      # the line after it is still line 2
        assert flow_io.apply_lines(originals, {"a.txt"}, reply)["a.txt"].decode("utf-8") == f"one{sep}two\nA\nB\n"


def test_deep_nesting_raises_valueerror(tmp_path):
    deep = "[" * 100000
    bare = tmp_path / "bare.json"
    bare.write_text(deep, encoding="utf-8")
    fenced = tmp_path / "fenced.json"
    fenced.write_text("```json\n" + deep + "\n```", encoding="utf-8")
    with pytest.raises(ValueError):
        flow_io.parse_reply(bare)
    with pytest.raises(ValueError):
        flow_io.parse_reply(fenced)
    with pytest.raises(ValueError):
        flow_io.load(bare)
    # Ordinary replies still parse.
    good = tmp_path / "good.json"
    good.write_text('{"status": "unchanged", "edits": [], "reason": "ok"}', encoding="utf-8")
    assert flow_io.parse_reply(good)["status"] == "unchanged"


def test_relative_root_passes(tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / "pkg").mkdir(parents=True)
    (work / "pkg" / "a.txt").write_bytes(b"same bytes\n")
    (tmp_path / "outside.txt").write_bytes(b"same bytes\n")
    monkeypatch.chdir(work)
    # An unchanged file under a relative root must not be reported as changed.
    flow_io.verify(Path("."), {"pkg/a.txt": b"same bytes\n"})
    # A real change is still refused.
    with pytest.raises(ValueError, match="file changed: pkg/a.txt"):
        flow_io.verify(Path("."), {"pkg/a.txt": b"other bytes\n"})
    # A name that escapes the root is still refused.
    with pytest.raises(ValueError, match="reached through a symlink"):
        flow_io.verify(Path("."), {"../outside.txt": b"same bytes\n"})


def test_symlink_is_not_reported_as_a_changed_file(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    root = base / "proj"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "README.md").write_bytes(b"data")
    links = []  # (link, target, path that must exist for the link to be active)
    original = Path.resolve

    def resolve(self, strict=False):
        found = original(self, strict)
        for link, target, marker in links:
            if (found == link or link in found.parents) and marker.exists():
                return target / found.relative_to(link)
        return found

    def make_link(link, target):
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except OSError:
            (shutil.copytree if target.is_dir() else shutil.copyfile)(target, link)
            links.append((link, target, base))

    monkeypatch.setattr(Path, "resolve", resolve)
    make_link(root / "README.md", root / "docs" / "README.md")
    make_link(root / "linked", root / "docs")
    make_link(base / "alias", root)

    for name in ("README.md", "linked/README.md"):
        with pytest.raises(ValueError, match=f"symlink: {name}"):
            flow_io.verify(root, {name: b"data"})
    flow_io.verify(base / "alias", {"docs/README.md": b"data"})
    with pytest.raises(ValueError, match="file changed: docs/README.md"):
        flow_io.verify(base / "alias", {"docs/README.md": b"other"})

    # The check leaves a marker; from then on src resolves to another tree with identical bytes.
    src = base / "out" / "builds" / "one" / "src"
    links.append((src, root / "docs", src / "swapped"))
    check = [sys.executable, "-c", "open('swapped', 'w').close()"]
    job = SimpleNamespace(output=base / "out", root=root, check=check, timeout=60, share_check_output=False)
    with pytest.raises(ValueError, match="check replaced the build folder"):
        flow_io.build(job, "one", {"README.md": b"data"})
    assert (src / "swapped").exists()


def test_build_keeps_executable_bits(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    origin = root / "check.cmd"
    origin.write_bytes(b"exit 0\n")
    origin.chmod(0o755)
    assert origin.stat().st_mode & 0o111, "the source must look executable for this test"

    calls = []
    real = Path.chmod

    def fake(self, mode, **kw):
        calls.append((Path(self), mode))
        return real(self, mode, **kw)

    monkeypatch.setattr(Path, "chmod", fake)
    job = SimpleNamespace(
        root=root,
        output=tmp_path / "out",
        check=[sys.executable, "-c", "pass"],
        witness=None,
        timeout=60,
        share_check_output=False,
    )
    feedback = flow_io.build(job, "c1", {"check.cmd": b"exit 0\n"})
    assert feedback == {"check_exit": 0}

    built = tmp_path / "out" / "builds" / "c1" / "src" / "check.cmd"
    assert any(p == built and mode & 0o111 for p, mode in calls), "executable bits were not copied to the build tree"
    if os.name != "nt":
        assert built.stat().st_mode & 0o100


def test_check_keeps_posix_locale(tmp_path, monkeypatch):
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("LC_CTYPE", "en_US.UTF-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    seen = {}

    def fake_popen(command, **kwargs):
        seen["env"] = dict(kwargs["env"])
        child = types.SimpleNamespace(pid=0, returncode=0, communicate=lambda data=None, timeout=None: (None, None))
        return contextlib.nullcontext(child)

    monkeypatch.setattr(flow_io.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(flow_io, "job_object", lambda pid: None)
    job = types.SimpleNamespace(
        root=tmp_path,
        output=tmp_path.resolve(),
        check=["check"],
        witness=None,
        timeout=30,
        share_check_output=False,
    )
    feedback = flow_io.build(job, "cand", {"a.txt": b"x\n"})
    assert feedback == {"check_exit": 0}
    env = seen["env"]
    assert "ANTHROPIC_API_KEY" not in env  # credentials are still stripped
    assert env.get("LC_ALL") == "C.UTF-8"
    assert env.get("LC_CTYPE") == "en_US.UTF-8"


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


# put() and dump() wrote over the earlier result in place.

def test_put_that_fails_midway_keeps_the_earlier_content(tmp_path, monkeypatch):
    path = tmp_path / "out" / "selected.patch"
    flow_io.put(path, "the earlier patch\n")
    monkeypatch.setattr(Path, "write_bytes", _half_then(OSError(errno.ENOSPC, "No space left on device")))
    with pytest.raises(OSError):
        flow_io.put(path, "a new and longer patch\n" * 4)
    monkeypatch.undo()
    assert path.read_bytes() == b"the earlier patch\n", "the earlier content was lost to a write that failed"
    assert [p.name for p in path.parent.iterdir()] == ["selected.patch"], "the failed write left a file behind"


def test_dump_interrupted_midway_leaves_json_that_still_loads(tmp_path, monkeypatch):
    path = tmp_path / "result.json"
    flow_io.dump(path, {"selected": "w1"})
    monkeypatch.setattr(Path, "write_bytes", _half_then(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        flow_io.dump(path, {"selected": "w2", "calls": list(range(50))})
    monkeypatch.undo()
    assert path.read_bytes() == b'{\n  "selected": "w1"\n}\n'
    assert flow_io.load(path) == {"selected": "w1"}
    assert [p.name for p in tmp_path.iterdir()] == ["result.json"]


def test_put_still_replaces_and_creates(tmp_path):
    path = tmp_path / "deep" / "er" / "SUMMARY.md"
    flow_io.put(path, "one\r\ntwo\n")
    assert path.read_bytes() == b"one\r\ntwo\n"  # Bytes as given: no newline translation.
    flow_io.put(path, "short")
    assert path.read_bytes() == b"short"
    assert [p.name for p in path.parent.iterdir()] == ["SUMMARY.md"]


def test_put_waits_out_a_reader_that_holds_the_target_for_a_moment(tmp_path, monkeypatch):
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
    flow_io.put(path, "new")
    assert path.read_bytes() == b"new" and len(calls) == 3
    # One that never lets go still fails, with the earlier content whole and nothing left beside it.
    monkeypatch.setattr(flow_io.os, "replace", _always_denied)
    with pytest.raises(PermissionError):
        flow_io.put(path, "newer")
    assert path.read_bytes() == b"new" and [p.name for p in tmp_path.iterdir()] == ["result.json"]


def _always_denied(src, dst):
    raise PermissionError(errno.EACCES, "Access is denied", str(dst))


# an edit could carry a control character that the next pack refuses in the patched file.

def _edit_tree(text):
    reply = {"status": "fix", "edits": [{"file": "a.py", "line": 2, "text": text}], "reason": "r"}
    return flow_io.apply_lines({"a.py": b"one\ntwo\nthree\n"}, {"a.py"}, reply)["a.py"]


@pytest.mark.parametrize("char", ["\x0c", "\x1b", "\x7f", "\x01", "\x08", "\x0b", "\x1f", "\x00", "\r"])
def test_edit_text_with_a_control_character_the_file_lacks_is_refused(char):
    with pytest.raises(ValueError, match="invalid replacement text"):
        _edit_tree(f"tw{char}o")


def test_tab_newline_and_other_text_still_apply():
    assert _edit_tree("\ttwo\n\tand a half") == b"one\n\ttwo\n\tand a half\nthree\n"
    assert _edit_tree("d\u00e9j\u00e0 \u2028 \U0001f600") == "one\nd\u00e9j\u00e0 \u2028 \U0001f600\nthree\n".encode()


def test_an_edit_keeps_a_control_character_its_file_already_has():
    # The packer took the file with its form feed, so a fix to that line may keep it. NUL and CR stay refused.
    originals = {"a.py": b"one\n\x0ctwo\nthree\n"}
    reply = {"status": "fix", "edits": [{"file": "a.py", "line": 2, "text": "\x0cTWO"}], "reason": "r"}
    assert flow_io.apply_lines(originals, {"a.py"}, reply)["a.py"] == b"one\n\x0cTWO\nthree\n"
    reply["edits"][0]["text"] = "\x0cTW\x1bO"
    with pytest.raises(ValueError, match="invalid replacement text"):
        flow_io.apply_lines(originals, {"a.py"}, reply)
    for char in "\x00\r":
        reply["edits"][0]["text"] = f"tw{char}o"
        with pytest.raises(ValueError, match="invalid replacement text"):
            flow_io.apply_lines({"a.py": b"one\r\ntw\x00o\r\n"}, {"a.py"}, reply)


def test_unpaired_surrogate_never_reaches_an_edit(tmp_path):
    """Why a lone surrogate cannot happen: the reply is refused, as a ValueError, when it is parsed."""
    path = tmp_path / "reply.json"
    path.write_text('{"status": "fix", "edits": [{"file": "a.py", "line": 2, "text": "\\ud83d"}], "reason": "r"}', "utf-8")
    with pytest.raises(ValueError):
        flow_io.parse_reply(path)


# a check that could not start left builds/<name>/src behind, so the next try stopped at its mkdir.

def test_a_check_that_cannot_start_leaves_no_build_folder_to_trip_the_retry(tmp_path):
    job = _job(tmp_path, check=["no-such-program"])
    with pytest.raises(OSError):  # workflow.py turns an OSError here into its own "cannot run" stop, so it stays one.
        flow_io.build(job, "baseline", {"a.py": b"x\n", "pkg/b.py": b"y\n"})
    assert not (job.output / "builds" / "baseline" / "src").exists(), "the copied tree was left behind"
    job.check = [sys.executable, "-c", "pass"]
    assert flow_io.build(job, "baseline", {"a.py": b"x\n", "pkg/b.py": b"y\n"}) == {"check_exit": 0}


def test_a_witness_that_cannot_start_leaves_no_build_folder_and_no_witness_file(tmp_path):
    job = _job(tmp_path, witness=["no-such-program"])
    with pytest.raises(OSError):
        flow_io.build(job, "witness-w1", {"a.py": b"x\n"}, witness={"k": 1})
    folder = job.output / "builds" / "witness-w1"
    assert not (folder / "src").exists() and not (folder / "witness.json").exists()


# a witness too large for the pipe, given to a command that never reads it, outlived job.timeout on Windows.

def test_timeout_holds_when_the_witness_command_never_reads_a_large_witness(tmp_path, monkeypatch):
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
    assert not hung, "build() was still waiting 13 s after a 2 s timeout"
    assert result == [{"check_exit": flow_io.TIMED_OUT}]


def test_witness_still_reaches_the_command_whole(tmp_path):
    script = "import json, sys; w = json.load(sys.stdin); print(len(w['pad']), w['note']); sys.exit(1)"
    job = _job(tmp_path, witness=[sys.executable, "-c", script])
    witness = {"pad": "x" * 300_000, "note": "caf\u00e9"}
    assert flow_io.build(job, "witness-w1", {"a.py": b"x\n"}, witness=witness) == {"check_exit": 1}
    log = (job.output / "builds" / "witness-w1" / "check.log").read_bytes()
    assert log.split()[0] == b"300000"
    assert not (job.output / "builds" / "witness-w1" / "witness.json").exists(), "the witness file was left behind"
    # The check itself still gets no input.
    job.check = [sys.executable, "-c", "import sys; sys.exit(len(sys.stdin.read()))"]
    assert flow_io.build(job, "plain", {"a.py": b"x\n"}) == {"check_exit": 0}


# Ctrl-C during a check stopped only the command itself, not what it had started.

TREE_CHECK = r"""
import subprocess, sys, time
child = "import os, sys, time\nopen(sys.argv[2], 'w').write(str(os.getpid()))\n" \
        "end = time.time() + LIVES\nwhile time.time() < end:\n" \
        "    open(sys.argv[1], 'a').write('tick\\n')\n    time.sleep(0.1)\n"
subprocess.Popen([sys.executable, "-c", child, *sys.argv[1:3]], stdin=subprocess.DEVNULL)
time.sleep(LIVES)
""".replace("LIVES", str(LIVES))


def test_interrupt_during_a_check_stops_the_processes_it_started(tmp_path, monkeypatch):
    ticks, pid = tmp_path / "ticks.txt", tmp_path / "pid.txt"

    class Interrupted(subprocess.Popen):
        def communicate(self, *args, **kwargs):
            end = time.monotonic() + 20
            while not ticks.exists() and time.monotonic() < end:
                time.sleep(0.05)
            raise KeyboardInterrupt  # Ctrl-C once the check's own child is running.

    monkeypatch.setattr(subprocess, "Popen", Interrupted)
    job = _job(tmp_path, check=[sys.executable, "-c", TREE_CHECK, str(ticks), str(pid)])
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
    assert after == before, "a process the check started still runs after the interrupt"


# an interrupt or an error between stop_tree's freeze pass and its kill pass left the check's processes frozen.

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
def test_stop_tree_cut_short_still_kills_what_it_froze(monkeypatch, error):
    sent, process = _posix_stop(monkeypatch, [{100: 4242, 7: 1}, error])
    with pytest.raises(type(error)):
        flow_io.stop_tree(process, None)
    assert [pid for pid, sig in sent if sig == "stop"] == [4242, 100]
    assert {(4242, "kill9"), (100, "kill9"), (4242, "kill")} <= set(sent), "a frozen process was never killed"


def test_stop_tree_uncut_freezes_then_kills_every_level(monkeypatch):
    sent, process = _posix_stop(monkeypatch, [{100: 4242, 7: 1}, {100: 4242, 101: 100, 7: 1}, {100: 4242, 101: 100}])
    flow_io.stop_tree(process, None)
    assert sent == [(4242, "stop"), (100, "stop"), (101, "stop"), (4242, "kill9"), (100, "kill9"), (101, "kill9"), (4242, "kill")]
