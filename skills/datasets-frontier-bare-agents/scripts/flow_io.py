"""Workflow inputs, line edits and local checks. No calls to models here."""

from __future__ import annotations

import codecs
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def require(test, message):
    if not test:
        raise ValueError(message)


def put(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def dump(path: Path, obj):
    put(path, json.dumps(obj, indent=2, allow_nan=False) + "\n")


def unique(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def decode_json(text: str):
    obj = json.loads(text, object_pairs_hook=unique)
    json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
    return obj


def load(path: Path):
    return decode_json(path.read_text("utf-8-sig"))


def verify(root: Path, originals: dict[str, bytes]):
    for name, data in originals.items():
        path = root / name
        same = path.resolve() == path and path.is_file() and path.read_bytes() == data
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
    require(not process.returncode, "Prefetch refused the input. See prefetch.log")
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
        seen.add((name, line))
        if name not in changed:
            changed[name] = originals[name].decode("utf-8-sig").splitlines(keepends=True)
        lines = changed[name]
        require(1 <= line <= len(lines), f"line outside {name}")
        old = lines[line - 1]
        ending = old[len(old.rstrip("\r\n")) :]
        newline = ending or ("\r\n" if b"\r\n" in originals[name] else "\n")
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


def build(job, name, candidate, witness=None):
    """Run only the user-supplied check. The copied tree is NOT a sandbox."""
    src = job.output / "builds" / name / "src"
    src.mkdir(parents=True)
    for rel, raw in candidate.items():
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    log = src.parent / "check.log"
    # Keep model credentials out of the check's inherited environment.
    keep = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG"}
    # Toolchains such as go and npm need these to find the user's profile and caches.
    keep |= {"HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "XDG_CACHE_HOME"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    io = {"stdin": subprocess.DEVNULL} if witness is None else {"input": json.dumps(witness).encode()}
    command = job.check if witness is None else job.witness
    with log.open("wb") as f:
        result = subprocess.run(
            command,
            cwd=src,
            env=env,
            shell=False,
            timeout=job.timeout,
            stdout=f,
            stderr=subprocess.STDOUT,
            check=False,
            **io,
        )
    verify(src, candidate)
    feedback = {"check_exit": result.returncode}
    if witness is None and job.share_check_output and result.returncode:
        with log.open("rb") as f:
            f.seek(max(0, log.stat().st_size - 2000))
            feedback["check_tail"] = f.read().decode("utf-8", errors="replace")
    return feedback
