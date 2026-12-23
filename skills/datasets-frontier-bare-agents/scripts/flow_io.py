"""Workflow inputs, line edits and local checks. No calls to models here."""

from __future__ import annotations

import codecs
import ctypes
import difflib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path


def require(test, message):
    if not test:
        raise ValueError(message)


def put(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write beside the target, then move over it, so a failed or interrupted write keeps the earlier content whole.
    temp = path.with_name(f"{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        temp.write_bytes(text.encode("utf-8"))
        for wait in (0.05, 0.1, 0.2, 0.4, None):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                # On Windows a reader or another run can hold the target open for a moment. Wait it out, briefly.
                if wait is None:
                    raise
                time.sleep(wait)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def dump(path: Path, obj):
    put(path, json.dumps(obj, indent=2, allow_nan=False) + "\n")


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def decode_json(text: str):
    try:
        obj = json.loads(text, object_pairs_hook=unique)
        json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None
    return obj


def load(path: Path):
    return decode_json(path.read_text("utf-8-sig"))


def verify(root: Path, originals: dict[str, bytes]):
    base = root.resolve()
    for name, data in originals.items():
        path = base / name
        require(path.resolve() == path, f"file is reached through a symlink: {name}")
        same = path.is_file() and path.read_bytes() == data
        require(same, f"file changed: {name}")


def snapshot(job):
    """Pack once. Verify both halves of the hand-off and pin the exact original bytes."""
    out = job.output
    dump(out / "files.json", job.files)
    dest = out / "input"
    with (out / "prefetch.log").open("wb") as log:
        process = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                job.prefetch,
                "--root",
                job.root,
                "--files",
                out / "files.json",
                "--out",
                dest,
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=False,
        )
    require(
        not process.returncode,
        f"Prefetch refused the input or failed (exit {process.returncode}). See {out / 'prefetch.log'}",
    )
    manifest = load(dest / "manifest.json")
    body = (dest / "packet.md").read_bytes()
    originals = {name: (dest / "src" / name).read_bytes() for name in job.files}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in originals.items()}
    require(
        isinstance(manifest, dict)
        and manifest.get("files") == hashes
        and manifest.get("bytes") == len(body)
        and manifest.get("packet_sha256") == hashlib.sha256(body).hexdigest(),
        "Prefetch manifest mismatch",
    )
    verify(job.root, originals)
    return originals, body.decode("utf-8")


def parse_reply(path: Path, judge=False, *, evidence=False, fenced=None):
    """Accept one outer Markdown fence only for model replies. Keep the source file untouched."""
    text = path.read_text("utf-8-sig").strip(" \t\r\n")
    wrapper = re.fullmatch(r"```[ \t]*(?:json[ \t]*)?\n(.*)\n[ \t]*```", text, re.I | re.S | re.ASCII)
    reply = decode_json(wrapper[1] if wrapper else text)
    require(isinstance(reply, dict), f"expected one JSON object in {path.name}")
    if wrapper and fenced is not None:
        fenced.append(path.name)
    if evidence:
        return reply  # The challenge and adjudication checks also need the proposed files.
    fields = {"choice", "reason"} if judge else {"status", "edits", "reason"}
    require(
        set(reply) == fields and isinstance(reply["reason"], str) and reply["reason"].strip(),
        f"expected {sorted(fields)} and a reason in {path.name}",
    )
    if judge:
        require(isinstance(reply["choice"], str), "expected a blind choice ID")
    else:
        require(
            reply["status"] in ("fix", "unchanged", "insufficient") and isinstance(reply["edits"], list),
            f"invalid status or edits in {path.name}",
        )
    return reply


def apply_lines(originals, editable, reply):
    """Index the original lines once, so a multiline replacement cannot move later targets."""
    edits = reply["edits"]
    require(bool(edits) == (reply["status"] == "fix"), "only fix requires and permits edits")
    changed, seen = {}, set()
    for edit in edits:
        require(
            isinstance(edit, dict) and set(edit) == {"file", "line", "text"},
            "each edit needs exactly file, line and text",
        )
        name, line, text = edit["file"], edit["line"], edit["text"]
        require(isinstance(name, str) and name in editable, "edit outside editable paths")
        require(type(line) is int and (name, line) not in seen, "invalid or duplicate line")
        require(isinstance(text, str) and not re.search(r"[\x00\r]", text), "invalid replacement text")
        # The packer refuses other control characters in a source file, so a fix may keep one its file has, not add one.
        odd = set(re.findall(r"[\x01-\x08\x0b-\x1f\x7f]", text))
        require(all(char.encode() in originals[name] for char in odd), "invalid replacement text")
        seen.add((name, line))
        if name not in changed:
            # Lines end only at LF, as in the packet and in patch(); str.splitlines breaks at form feed and others.
            changed[name] = re.findall(r"[^\n]*\n|[^\n]+", originals[name].decode("utf-8-sig"))
        lines = changed[name]
        require(1 <= line <= len(lines), f"line outside {name}")
        old = lines[line - 1]
        ending = re.search(r"(?:\r\n|\n|\r)?\Z", old)[0]  # Only the end of the line: a lone CR inside it is part of the text replaced.
        newline = ending if ending else ("\r\n" if b"\r\n" in originals[name] else "\n")
        lines[line - 1] = text.replace("\n", newline) + ending
    result = originals.copy()
    for name, lines in changed.items():
        encoding = "utf-8-sig" if originals[name].startswith(codecs.BOM_UTF8) else "utf-8"
        result[name] = "".join(lines).encode(encoding)
    require(not edits or result != originals, "a fix must change at least one line")
    return result


def patch(originals, candidate):
    """Preserve line endings and emit an applicable diff even for a missing final LF."""
    parts = []
    for name, raw in originals.items():
        if raw == candidate[name]:
            continue
        # Diff lines end only at LF; str.splitlines also breaks at form feed, lone CR, U+2028 and others.
        before = re.findall(r"[^\n]*\n|[^\n]+", raw.decode())
        after = re.findall(r"[^\n]*\n|[^\n]+", candidate[name].decode())
        for line in difflib.unified_diff(before, after, f"a/{name}", f"b/{name}"):
            parts.append(line)
            if not line.endswith("\n"):
                parts.append("\n\\ No newline at end of file\n")
    return "".join(parts)


TIMED_OUT = "timeout"  # check_exit for a check stopped at job.timeout. No process can return it itself.


def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = k32.OpenProcess.restype = ctypes.c_void_p
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    return k32


def job_object(pid):
    """On Windows, hold the check in a Job Object so a timeout can stop its descendants. No limits are set.
    One started before the check is assigned stays outside."""
    if os.name != "nt":
        return None
    k32 = _kernel32()
    tree = k32.CreateJobObjectW(None, None)
    handle = k32.OpenProcess(0x0101, False, pid)  # PROCESS_TERMINATE | PROCESS_SET_QUOTA
    held = bool(tree and handle and k32.AssignProcessToJobObject(tree, handle))
    if handle:
        k32.CloseHandle(handle)
    if tree and not held:
        k32.CloseHandle(tree)
    return tree if held else None


def parents():
    """Map every live PID to its parent PID on POSIX, without relying on PATH."""
    table = {}
    if Path("/proc/self/stat").exists():
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                try:
                    stat = (entry / "stat").read_text("utf-8", errors="replace")
                    table[int(entry.name)] = int(stat.rpartition(")")[2].split()[1])
                except (OSError, ValueError, IndexError):
                    pass  # The process ended while it was being read.
        return table
    try:
        listing = subprocess.run(
            ["/bin/ps", "-A", "-o", "pid=", "-o", "ppid="],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return table
    for line in listing.decode("ascii", errors="replace").splitlines():
        pair = line.split()
        if len(pair) == 2 and pair[0].isdigit() and pair[1].isdigit():
            table[int(pair[0])] = int(pair[1])
    return table


def send(pid, sig):
    try:
        os.kill(pid, sig)
    except OSError:
        pass  # Already gone, or not ours to signal.


def stop_tree(process, tree):
    """Stop a timed-out check and the processes it started. One that cut its tie to the check, as a daemon does, can survive."""
    if tree and _kernel32().TerminateJobObject(tree, 1):
        return
    found = []
    try:
        # One already collected has given its id back: it may be another program's by now.
        level = [process.pid] if os.name == "posix" and process.returncode is None else []
        while level:  # Freeze each level before listing its children, so none can fork unseen.
            found += level
            for pid in level:
                send(pid, signal.SIGSTOP)
            level = [pid for pid, parent in parents().items() if parent in level and pid not in found]
    finally:
        # Also after a second Ctrl-C or a failed listing: a frozen process holds its files and ports until killed.
        for pid in found:
            send(pid, signal.SIGKILL)
        process.kill()


def build(job, name, candidate, witness=None):
    """Run only the user-supplied check. The copied tree is NOT a sandbox."""
    src = job.output / "builds" / name / "src"
    src.mkdir(parents=True)
    for rel, raw in candidate.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        origin = job.root / rel
        if origin.is_file():
            # write_bytes drops the mode; a check such as ./run_tests.sh needs its executable bits.
            bits = origin.stat().st_mode & 0o111
            if bits:
                path.chmod(path.stat().st_mode & 0o777 | bits)
    base = src.resolve()  # verify() follows a linked root, so pin where the tree is before the check runs.
    log = src.parent / "check.log"
    # Keep model credentials out of the check's inherited environment.
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG"}
    # A POSIX shell may set its locale through these alone, with LANG unset.
    keep |= {"LC_ALL", "LC_CTYPE"}
    # Toolchains such as go and npm need these to find the user's profile and caches.
    keep |= {"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "XDG_CACHE_HOME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    command = job.check if witness is None else job.witness
    # The witness goes in as a file, not a pipe: on Windows communicate() fills a pipe before it looks at the
    # timeout, so a command that never reads a large witness would never time out.
    feed = Path(os.devnull) if witness is None else src.parent / "witness.json"
    if witness is not None:
        feed.write_bytes(json.dumps(witness).encode())
    try:
        with log.open("wb") as f, feed.open("rb") as stdin:
            try:
                started = subprocess.Popen(
                    command, cwd=src, env=env, shell=False, stdin=stdin, stdout=f, stderr=subprocess.STDOUT
                )
            except OSError:
                # Nothing ran. Take the copied tree away, or the next build of this name stops at the mkdir above.
                shutil.rmtree(src, ignore_errors=True)
                raise
            with started as process:
                tree = job_object(process.pid)
                try:
                    process.communicate(timeout=job.timeout)
                    code = process.returncode
                except subprocess.TimeoutExpired:
                    # A timeout is a failed check, not a crash: stop the whole tree and report it.
                    stop_tree(process, tree)
                    process.wait()
                    code = TIMED_OUT
                except BaseException:
                    # Ctrl-C too: closing the Job Object handle stops nothing, so what the check started would run on.
                    stop_tree(process, tree)
                    raise
                finally:
                    if tree:
                        _kernel32().CloseHandle(tree)
    finally:
        if witness is not None:
            try:
                feed.unlink(missing_ok=True)  # The build folder keeps the check's log, not a copy of its input.
            except OSError:
                pass  # A process the witness left running still holds it open.
    require(src.resolve() == base, f"check replaced the build folder: {src}")
    verify(src, candidate)
    feedback = {"check_exit": code}
    if witness is None and job.share_check_output and code:
        with log.open("rb") as f:
            f.seek(max(0, log.stat().st_size - 2000))
            feedback["check_tail"] = f.read().decode("utf-8", errors="replace")
    return feedback
