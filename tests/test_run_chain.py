"""Tests for run_chain.py. Offline."""
import argparse
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

import run_chain
from run_chain import Chain, Stop

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


BRIDGE = r'''
import sys
def call(index, route, body):
    if "refuse" in body["quote"]:
        print("holder refuses")
        sys.exit(4)
    if "crash" in body["quote"]:
        raise RuntimeError("boom")
    return {"confirmed": True}
if __name__ == "__main__":
    call(sys.argv[1], "/confirm", {"path": sys.argv[3], "line": int(sys.argv[4]), "quote": sys.argv[5]})
    print("CONFIRMED on that exact line: ok")
'''


QUOTES = ((1, "these words are fine"), (2, "the holder will refuse this"), (3, "this one makes it crash"))


def test_bridge_failure_drops_pick_with_reason(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.md").write_text("one\ntwo\nthree\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1 be clear\n", encoding="utf-8")
    (tmp_path / "bridge.py").write_text(BRIDGE, encoding="utf-8")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = {"source_root": "src", "rules_file": "RULES.md", "output": "out", "workflows": [{"name": "A", "files": ["a.md"]}],
           "tiers": {k: tier for k in ("readers", "writers", "reviewers", "deciders")}}
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    args = argparse.Namespace(launcher=None, launcher_overhead_usd=None, bridge=str(tmp_path / "bridge.py"),
                              live_index=str(tmp_path), cap_usd=5.0, over_cap_ok=False)
    chain = run_chain.Chain(str(tmp_path / "chain.json"), args)

    def hang(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])

    # One process a pick, as when load_bridge refuses the import.
    chain._bridge = None
    with monkeypatch.context() as m:
        m.setattr(run_chain.subprocess, "run", hang)
        try:
            timed = chain.bridge_confirms("a.md", 1, "a quote that takes too long")
        except subprocess.TimeoutExpired:
            timed = "raised TimeoutExpired"
    assert timed is False, f"a timed-out bridge must drop the pick, not end the run: {timed}"
    assert [chain.bridge_confirms("a.md", n, w) for n, w in QUOTES] == [True, False, False]
    assert [f["reason"] for f in chain.bridge_failures] == [
        "the bridge timed out (120 s)", "the holder refused (exit 4)", "the bridge failed (exit 1)"]

    # In this process, through w1: the summary and the result carry the count and the reasons.
    del chain._bridge
    chain.bridge_failures.clear()
    chain.snap = chain.src
    answer = "\n".join(f"PICK @@ a.md @@ {n} @@ {w} @@ R1 @@ unclear" for n, w in QUOTES)
    monkeypatch.setattr(chain, "oneshot", lambda stage, n: None)
    monkeypatch.setattr(chain, "answer", lambda stage, stem: answer)
    chain.w1()
    assert chain._bridge is not None
    picks = json.loads((chain.out / "w1/picks.json").read_text(encoding="utf-8"))
    assert [p["line"] for p in picks["A1"]] == [1]
    failed = json.loads((chain.out / "w1/bridge_failures.json").read_text(encoding="utf-8"))
    assert [(f["line"], f["reason"]) for f in failed] == [
        (2, "the holder refused (exit 4)"), (3, "the bridge failed (RuntimeError)")]
    assert "3 handed back, 1 confirmed on their line, 2 thrown out" in chain.stat[-2]
    assert "1 the holder refused (exit 4), 1 the bridge failed (RuntimeError)" in chain.stat[-1]


def test_notes_and_verdicts_counted_once_outside_edits(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.md").write_text("# Title\nNOTE: run dry first\nend\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1: be right", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({
        "source_root": "src", "rules_file": "RULES.md", "output": "out",
        "workflows": [{"name": "A", "files": ["a.md"]}],
        "tiers": {name: tier for name in run_chain.TIER_OF.values()}}), encoding="utf-8")
    args = argparse.Namespace(launcher=None, launcher_overhead_usd=None, bridge=None, live_index=None)
    chain = run_chain.Chain(config, args)
    chain.snapshot()
    run_chain.dump(chain.out / "w1/picks.json", {"A1": []})

    note = "NOTE @@ a.md @@ 1 @@ the owner must choose a title"
    quoted = "  NOTE: always run dry first\nVERDICT @@ sample @@ REAL @@ quoted from the file\n"
    cut = ("=== EDIT\npath: a.md\nline: 2\nrule: R1\nwhy: clearer\n"
           "--- before\nNOTE: run dry first\n--- after\n" + quoted)
    block = cut + "=== END\n"
    # name: (answer, (edits kept, notes, real, not))
    cases = {
        "verdict fields": ("VERDICT @@ A1-1-1 @@ NOT @@ REAL fault is on the next line\n"
                           "VERDICT @@ A1-1-2 @@ REAL @@ NOTE the missing flag\n", (0, [], 1, 1)),
        "whole block": (block + note, (1, [note], 0, 0)),
        "note between blocks": (block + note + "\n" + block, (2, [note], 0, 0)),
        "block with no END": (note + "\n" + cut, (0, [note], 0, 0)),
        "block with no before": ("=== EDIT\npath: a.md\n=== END\n" + note + "\n" + block, (1, [note], 0, 0)),
        "quoted END": (block + quoted + "=== END\n" + note, (1, [note], 0, 0)),
    }
    monkeypatch.setattr(chain, "oneshot", lambda stage, n: None)
    monkeypatch.setattr(chain, "failed", lambda stage, stem: False)
    wrong = {}
    for name, (answer, want) in cases.items():
        monkeypatch.setattr(chain, "answer", lambda stage, stem, text=answer: text)
        chain.w2()
        out = chain.load("w2/edits.json")["A1"]
        got = (len(out["edits"]), out["notes"], out["real"], out["not"])
        if got != want:
            wrong[name] = got
    assert wrong == {}


def test_unreadable_or_locked_file_is_not_applied(tmp_path, monkeypatch):
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    names = ["a.md", "b.md", "c.md", "d.md"]
    src, target = tmp_path / "plugins", tmp_path / "worktree"
    for folder in (src, target):
        folder.mkdir()
        for n in names:
            (folder / n).write_bytes(b"intro\nstep one\nend\n")
    (target / "b.md").write_bytes(b"caf\xe9\nstep one\nend\n")   # cp1252, not UTF-8
    (tmp_path / "RULES.md").write_bytes(b"R1 be clear\n")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = tmp_path / "chain.json"
    cfg.write_text(json.dumps({"source_root": "plugins", "rules_file": "RULES.md", "output": "chain-out",
                               "workflows": [{"name": "A", "files": names}],
                               "tiers": {t: tier for t in run_chain.TIER_OF.values()}}), encoding="utf-8")
    # Real progress for the real `checked`: every stage is fingerprinted by the chain itself.
    chain = run_chain.Chain(str(cfg), argparse.Namespace(launcher=None, launcher_overhead_usd=None))
    chain.snapshot(fresh=True)
    out = chain.out
    for s in run_chain.STAGES:
        (out / s / "packets").mkdir(parents=True)
    run_chain.dump(out / "w1/picks.json", {})
    run_chain.dump(out / "w2/edits.json", {})
    edits = [{"id": f"F{i}", "path": n, "line": "2", "rule": "R1", "why": "w", "before": "step one",
              "after": "step 1"} for i, n in enumerate(names, 1)]
    run_chain.dump(out / "final/A-edits.json", {"edits": edits, "dropped": []})
    run_chain.put(out / "final/A-FINAL.md", "kept 4\n")
    run_chain.put(out / "final/attempt.txt", "1")
    done = {s: chain.fingerprint(s) for s in [*run_chain.STAGES, "final"]}
    run_chain.dump(out / "progress.json", {"attempt": "1", "inputs": chain.inputs(chain.snap), "completed": done})
    real = run_chain.swap

    def locked(p, data):
        if p.name == "c.md":
            raise PermissionError("c.md is locked")
        real(p, data)

    monkeypatch.setattr(run_chain, "swap", locked)
    argv = ["apply", str(cfg), "--target", str(target)]
    assert run_chain.main(argv) == 1          # the old code exits 2 here, on b.md
    report = (out / "final/APPLY.md").read_text(encoding="utf-8")
    assert "applied      F1  a.md" in report and "applied      F4  d.md" in report
    assert "NOT APPLIED  F2  b.md" in report and "NOT APPLIED  F3  c.md" in report
    assert (target / "d.md").read_bytes() == b"intro\nstep 1\nend\n"
    assert (target / "c.md").read_bytes() == b"intro\nstep one\nend\n"
    # The lock is gone: c.md goes in now, a.md and d.md are left alone, b.md is still left out.
    monkeypatch.setattr(run_chain, "swap", real)
    assert run_chain.main(argv) == 1
    assert (target / "c.md").read_bytes() == b"intro\nstep 1\nend\n"
    assert (target / "a.md").read_bytes() == b"intro\nstep 1\nend\n"
    newest = (out / "final/APPLY.md").read_text(encoding="utf-8").split("# Applied to")[1]
    assert "applied      F3  c.md" in newest and "NOT APPLIED  F2  b.md" in newest
    assert newest.count("already in") == 2


# name: (start, before, after, expected)
CASES = {
    "insert.md": (b"## Steps\nGo.\n", "## Steps", "## Steps\nDry.", b"## Steps\nDry.\nGo.\n"),
    "replace.md": (b"Go.\nEnd\n", "Go.", "Stop.", b"Stop.\nEnd\n"),
    "delete.md": (b"Go.\r\nEnd\n", "Go.", "", b"End\n"),
    "in_snapshot.md": (b"Go.\nEnd\n", "Go.", "Go.\n", b"Go.\n\nEnd\n"),
    "twice.md": (b"x\nEnd\n", "x", "x\nx", b"x\nx\nEnd\n"),
    "mostly_lf.md": (b"a\r\nb\nGo.\nEnd\n", "Go.", "Go.\nDry.", b"a\r\nb\nGo.\nDry.\nEnd\n"),
    "mostly_crlf.md": (b"a\nb\r\nGo.\r\nEnd\r\n", "Go.", "Go.\nDry.", b"a\nb\r\nGo.\r\nDry.\r\nEnd\r\n"),
}


def test_repeated_apply_and_line_endings(tmp_path, monkeypatch, capsys):
    out, target = tmp_path.resolve() / "out", tmp_path.resolve() / "target"
    (out / "final").mkdir(parents=True)
    target.mkdir()
    edits = [{"id": "NEW-1", "path": n, "before": c[1], "after": c[2]} for n, c in CASES.items()]
    (out / "final/A-edits.json").write_text(json.dumps({"edits": edits}), encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.out, chain.snap, chain.editable, chain.wf = out, out / "src", (".md",), {"A": {"A1": list(CASES)}}
    monkeypatch.setattr(chain, "checked", lambda stages: {})
    faults = []

    def fill(column, extra=b""):
        for name, case in CASES.items():
            (target / name).write_bytes(case[column] + extra)

    def check(label, column, extra=b""):
        faults.extend(f"{label}: {n}" for n, c in CASES.items() if (target / n).read_bytes() != c[column] + extra)

    def apply(label, says, extra=b""):
        code, said = chain.apply(target), capsys.readouterr().out.splitlines()[0]
        if (code, said) != (0, says):
            faults.append(f"{label}: exit {code}, {said}")
        check(label, 3, extra)

    def torn(path, data):
        with open(path, "wb") as f:
            f.write(data[:2])
        raise OSError("killed")

    fill(0)
    apply("first run, line endings", "7 applied, 0 not")
    apply("second run, repeat", "0 applied, 7 already applied, 0 not")
    fill(3, b"Note\n")
    apply("file changed since", "0 applied, 7 already applied, 0 not", b"Note\n")
    fill(0)
    with monkeypatch.context() as m:
        m.setattr(run_chain.Path, "write_bytes", torn)
        # No write lands, the report included: every edit is listed as not applied, and that is the exit code.
        if chain.apply(target) != 1 or "0 applied, 7 not" not in capsys.readouterr().out:
            faults.append("killed while writing: not reported as 7 not applied")
    check("killed while writing", 0)
    apply("target put back", "7 applied, 0 not")
    if (out / "final/APPLY.md").read_text(encoding="utf-8").count("# Applied to") != 4:
        faults.append("APPLY.md: an earlier report was lost")
    assert not faults, "\n".join(faults)


def test_wrapping_fences_come_off_after(tmp_path):
    (tmp_path / "a.md").write_text("top\nold line\nend\n\n```\ncode\n```\n", encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.snap = tmp_path
    chain.editable = (".md",)

    def parse(before, after):
        block = ("=== EDIT\npath: a.md\nline: 2\nrule: R1\nwhy: test\n"
                 f"--- before\n{before}\n--- after\n{after}\n=== END\n")
        return chain.parse_edits(block, ["a.md"], "E")

    # Both parts wrapped: the wrapper comes off both.
    good, dropped = parse("```\nold line\n```", "```\nnew line\n```")
    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("old line", "new line")]

    # Fences that are really in the file stay in the replacement.
    good, dropped = parse("```\ncode\n```", "```\nnew code\n```")
    assert not dropped
    assert good[0]["after"] == "```\nnew code\n```"

    # Only `before` wrapped: a complete code block inside the replacement is kept.
    after = "new line\n```\nrun this\n```"
    good, dropped = parse("```\nold line\n```", after)
    assert not dropped
    assert good[0]["after"] == after

    # An unbalanced fence cannot be unwrapped safely, so the edit is dropped.
    good, dropped = parse("```\nold line\n```", "```\nnew line")
    assert not good
    assert len(dropped) == 1


def test_bridge_code_does_not_run_at_import(tmp_path, monkeypatch):
    ran = []

    def hit():
        ran.append(1)
        return lambda f: f

    probe = types.ModuleType("at_import_probe")
    probe.hit = hit
    monkeypatch.setitem(sys.modules, "at_import_probe", probe)
    call = "def call(a, b, c):\n    return {}\n"
    cases = {
        "class_body": "class C:\n    hit()\n" + call,
        "decorator": "@hit()\n" + call,
        "default": "def call(a, b, c, t=hit()):\n    return {}\n",
        "guard_else": call + "if __name__ == '__main__':\n    pass\nelse:\n    hit()\n",
    }
    wrong = []
    for name, body in cases.items():
        ran.clear()
        path = tmp_path / f"{name}.py"
        path.write_text("from at_import_probe import hit\n" + body, encoding="utf-8")
        if run_chain.load_bridge(path) is not None or ran:
            wrong.append(name)
    assert wrong == []

    # An imported module that exits must mean the fallback, not the end of the chain.
    (tmp_path / "at_import_exits.py").write_text("raise SystemExit(7)\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    exits = tmp_path / "exits.py"
    exits.write_text("import at_import_exits\n" + call, encoding="utf-8")
    try:
        loaded = run_chain.load_bridge(exits)
    except SystemExit:
        loaded = "SystemExit escaped"
    assert loaded is None

    # A bridge that only defines things is still imported in this process.
    safe = tmp_path / "safe.py"
    safe.write_text('"""Doc."""\nimport os\nWAIT = 5\n'
                    "class Gone(Exception):\n    code = 3\n    @staticmethod\n    def f(x=None):\n        return x\n"
                    "def call(a: str, b, c, t=WAIT) -> dict:\n    return {}\n"
                    "if __name__ == '__main__':\n    call(1, 2, 3)\n", encoding="utf-8")
    assert run_chain.load_bridge(safe) is not None


def test_resolve_exact_wins_and_wrong_directory_is_refused():
    # An exact path wins over a longer path that ends the same way.
    assert run_chain.resolve("README.md", ["README.md", "a/README.md"]) == "README.md"
    assert run_chain.resolve("a/SKILL.md", ["x/a/SKILL.md", "a/SKILL.md"]) == "a/SKILL.md"

    # A path in another directory is not the file that shares its name.
    pool = ["a/SKILL.md", "a/notes.md"]
    assert run_chain.resolve("b/SKILL.md", pool) is None
    assert run_chain.resolve("x/a/SKILL.md", pool) is None

    # Bare names, shortened paths and harmless leading marks still resolve.
    assert run_chain.resolve("SKILL.md", pool) == "a/SKILL.md"
    assert run_chain.resolve("a/SKILL.md", ["x/a/SKILL.md"]) == "x/a/SKILL.md"
    for path in ("./a/SKILL.md", "/a/SKILL.md", "`a\\SKILL.md`"):
        assert run_chain.resolve(path, pool) == "a/SKILL.md"

    # An ambiguous bare name is still refused.
    assert run_chain.resolve("SKILL.md", ["a/SKILL.md", "b/SKILL.md"]) is None


def test_glob_skips_hidden_files(tmp_path):
    src = tmp_path.resolve() / "plugins"
    for rel in ("svc/a.md", "svc/.env", "svc/.npmrc", "pkg/m.md", "pkg/__pycache__/m.pyc", ".github/ci.md"):
        path = src / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("text\n", encoding="utf-8")
    chain = object.__new__(run_chain.Chain)
    chain.src = src
    chain.out = tmp_path.resolve() / "chain-out"   # files_of leaves the output folder out

    # A glob picks up the same files as the folder entry.
    assert chain.files_of(["svc"]) == ["svc/a.md"]
    assert chain.files_of(["svc/*"]) == ["svc/a.md"]
    assert chain.files_of(["pkg/**/*.*"]) == ["pkg/m.md"]

    # Hidden names the config spells out still go in.
    assert chain.files_of(["svc/.env"]) == ["svc/.env"]
    assert chain.files_of(["svc/.env*"]) == ["svc/.env"]
    assert chain.files_of([".github/*.md"]) == [".github/ci.md"]


def test_undecodable_input_is_refused_before_archiving(tmp_path, capsys):
    refs = tmp_path / "plugins" / "a" / "references"
    refs.mkdir(parents=True)
    (refs / "good.md").write_text("plain text\n", encoding="utf-8")
    (refs / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe")
    (tmp_path / "RULES.md").write_text("R1 be clear\n", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.01}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({
        "source_root": "plugins",
        "workflows": [{"name": "A", "files": ["a/references"]}],
        "rules_file": "RULES.md",
        "tiers": {name: tier for name in ("readers", "writers", "reviewers", "deciders")},
        "output": "chain-out",
    }), encoding="utf-8")
    launcher = tmp_path / "stub_launcher.py"
    launcher.write_text("raise SystemExit(9)\n", encoding="utf-8")
    earlier = tmp_path / "chain-out" / "final" / "SUMMARY.md"
    earlier.parent.mkdir(parents=True)
    earlier.write_text("earlier results\n", encoding="utf-8")

    code = run_chain.main(["run", str(config), "--launcher", str(launcher), "--over-cap-ok"])

    assert code == 2
    assert earlier.is_file(), "the earlier results were archived before the bad input was refused"
    assert not (tmp_path / "chain-out" / "previous").exists()
    assert "a/references/logo.png" in capsys.readouterr().err


def test_second_run_on_same_output_is_refused(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.md").write_text("one line of text\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1 be right\n", encoding="utf-8")
    launcher = tmp_path / "launcher.py"
    # Only the second run can really start it (the first run's launch is patched): it leaves a mark and does nothing else.
    launcher.write_text("import pathlib\npathlib.Path(__file__).with_name('agents-started').touch()\n", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({
        "source_root": "src", "rules_file": "RULES.md", "output": "out",
        "workflows": [{"name": "A", "files": ["a.md"]}],
        "tiers": {name: tier for name in ("readers", "writers", "reviewers", "deciders")},
    }), encoding="utf-8")
    argv = ["run", str(config), "--launcher", str(launcher), "--launcher-overhead-usd", "0"]
    progress = tmp_path / "out" / "progress.json"
    calls, second = [], []
    real_run = subprocess.run  # the patch below replaces it for every module

    def launch(cmd, **kwargs):
        calls.append(cmd)
        if len(calls) == 1:
            # The first run is inside its w1 launcher: start the same chain again, as a second terminal would.
            # A real process, so a guard held only in this one's memory does not pass.
            before = progress.read_bytes()
            other = real_run([sys.executable, run_chain.__file__, *argv], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            second.append((other.returncode, progress.read_bytes() == before, "Nothing started" in other.stderr))
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(run_chain.subprocess, "run", launch)
    assert run_chain.main(argv) == 4  # the stub launcher answers nothing
    # Refused before any agent started, and the live run's progress is untouched.
    assert second == [(2, True, True)]
    assert len(calls) == 1
    assert not (tmp_path / "agents-started").exists(), "the second run started its agents"

    # The folder is free again once the first run has ended, even though it failed.
    assert run_chain.main(argv) == 4
    assert len(calls) == 2


def test_line_range_uses_first_number(tmp_path, monkeypatch):
    words = "run the setup script before anything else"
    lines = [f"filler {i}" for i in range(1, 51)]
    lines[11] = lines[39] = words  # the same text on lines 12 and 40
    (tmp_path / "a.md").write_text("\n".join(lines), encoding="utf-8")

    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.slices = {"A1": ["a.md"]}
    chain.snap = tmp_path
    chain.args = SimpleNamespace(bridge=None)

    # Plain numbers, and a line part with no number, behave as before.
    assert chain.locate("A1", "a.md", "12", words) == ("a.md", 12)
    assert chain.locate("A1", "a.md", "line 40", words) == ("a.md", 40)
    assert chain.locate("A1", "a.md", "unknown", words) is None

    assert chain.locate("A1", "a.md", "12-14", words) == ("a.md", 12)
    assert chain.locate("A1", "a.md", "12 (see 40)", words) == ("a.md", 12)

    # With a bridge, the first number is the line it is asked to confirm.
    asked = []

    def confirms(rel, n, quote):
        asked.append((rel, n, quote))
        return True

    monkeypatch.setattr(chain, "bridge_confirms", confirms, raising=False)
    chain.args = SimpleNamespace(bridge="bridge.py")
    assert chain.locate("A1", "a.md", "12-14", words) == ("a.md", 12)
    assert asked == [("a.md", 12, words)]


PARSE_BRIDGE = '''
import sys


def call(index, route, body):
    if body["line"] == 1:
        raise ConnectionResetError("the holder dropped the connection")
    return {"confirmed": True}


if __name__ == "__main__":
    out = call(sys.argv[1], "/confirm", {"path": sys.argv[3], "line": int(sys.argv[4]), "quote": sys.argv[5]})
    print("CONFIRMED" if out["confirmed"] else "NOT CONFIRMED")
'''


def test_bridge_exception_is_not_confirmed(tmp_path):
    bridge = tmp_path / "bridge.py"
    bridge.write_text(PARSE_BRIDGE, encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.args = SimpleNamespace(bridge=str(bridge), live_index=str(tmp_path))
    chain.bridge_failures = []
    words = "some words copied from the line"

    # One process a pick: the failing pick is not confirmed, the next one is.
    assert chain.confirm_by_process("a.md", 1, words) is False
    assert chain.confirm_by_process("a.md", 2, words) is True

    # In this process: the same verdicts, and the failure does not stop the later pick.
    assert chain.bridge_confirms("a.md", 1, words) is False
    assert chain._bridge is not None
    assert chain.bridge_confirms("a.md", 2, words) is True


def test_unterminated_block_does_not_swallow_the_next(tmp_path):
    (tmp_path / "a.md").write_text("foo\nbaz\n", encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.snap = tmp_path
    chain.editable = (".md",)
    answer = ("=== EDIT\npath: a.md\n--- before\nfoo\n--- after\nbar\n"
              "=== EDIT\npath: a.md\n--- before\nbaz\n--- after\nqux\n=== END\n")

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert [(e["path"], e["before"], e["after"]) for e in good] == [("a.md", "baz", "qux")]
    assert len(dropped) == 1
    assert dropped[0]["path"] == "a.md"
    assert dropped[0]["before"] == "foo"
    assert dropped[0]["dropped"]


def test_fences_and_blank_lines_in_after(monkeypatch):
    chain = object.__new__(run_chain.Chain)
    chain.editable = (".md",)
    body = "top\nold line\n\nlast line\nend\n"
    monkeypatch.setattr(chain, "text", lambda rel: body, raising=False)

    def parse(before, after):
        answer = ("=== EDIT\npath: a.md\nline: 2\nrule: R1\nwhy: test\n"
                  f"--- before\n{before}\n--- after\n{after}\n=== END\n")
        good, dropped = chain.parse_edits(answer, ["a.md"], "E")
        assert len(good) == 1 and not dropped, dropped
        return good[0]["before"], good[0]["after"]

    # The plain wrapper cases are in test_wrapping_fences_come_off_after. Here: a wrapper round a code block that belongs to the replacement.
    block = "Run this:\n```bash\nls\n```"
    assert parse("```\nold line\n```", f"```\n{block}\n```") == ("old line", block)

    # A bare blank line between numbered lines is kept, in the replacement and in `before`.
    assert parse("2| old line", "2| first\n\n4| second") == ("old line", "first\n\nsecond")
    assert parse("2| old line\n\n4| last line", "2| new line") == ("old line\n\nlast line", "new line")


def test_nested_wrapper_and_unclear_fences(monkeypatch):
    """The two fence fixes together: a wrapper that is certain comes off, an unclear one drops the edit."""
    chain = object.__new__(run_chain.Chain)
    chain.editable = (".md",)
    monkeypatch.setattr(chain, "text", lambda rel: "top\nold line\nend\n", raising=False)

    def parse(before, after):
        answer = f"=== EDIT\npath: a.md\n--- before\n{before}\n--- after\n{after}\n=== END\n"
        good, dropped = chain.parse_edits(answer, ["a.md"], "E")
        assert len(good) + len(dropped) == 1
        return good[0]["after"] if good else None

    both, block = "```\nold line\n```", "```bash\nls\n```"
    # A named fence cannot close the one above it, so the outer pair is a wrapper.
    assert parse(both, f"```\nRun:\n{block}\n{block}\n```") == f"Run:\n{block}\n{block}"
    # Bare fences may be a wrapper or two blocks side by side: never guess.
    assert parse(both, "```\na\n```\nand\n```\nb\n```") is None
    assert parse(both, "```\na\n```\n```bash\nb\n```") is None
    # Half a wrapper comes off only where both parts carry the same half.
    assert parse("```\nold line", "```\nnew line") == "new line"
    assert parse("old line\n```", "new line\n```") == "new line"
    assert parse("```\nold line", "new line\n```") is None


STUB = r'''
import json, sys
from pathlib import Path
a = sys.argv[1:]
val = lambda f: a[a.index(f) + 1]
packets, out = Path(val("--packets-dir")), Path(val("--out-dir"))
stage = out.parent.name
answers = {
    "w1": "DONE 0",
    "w2": "=== EDIT\npath: a.md\nline: 1\nrule: R1\nwhy: x\n--- before\nold line\n--- after\nnew line\n=== END\n",
    "w3": "DONE.",
    "w4": "=== FINAL\nkept 0, changed 0, dropped 1, added 0\n",
}
out.mkdir(parents=True, exist_ok=True)
bad = False
for p in sorted(packets.glob("*.md")):
    ok = not (stage == "w1" and p.stem == "A1-2")
    bad = bad or not ok
    if ok:
        (out / (p.stem + ".answer.md")).write_text(answers[stage], encoding="utf-8")
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"packet": str(p), "ok": ok, "cost_usd": 0.01}) + "\n")
sys.exit(10 if bad else 0)
'''


def test_resume_keeps_exit_6_for_reused_failures(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.md").write_text("old line\nother line\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1: be new\n", encoding="utf-8")
    stub = tmp_path / "stub.py"
    stub.write_text(STUB, encoding="utf-8")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({
        "source_root": "src", "rules_file": "RULES.md",
        "workflows": [{"name": "A", "files": ["a.md"]}],
        "tiers": {"readers": {**tier, "lenses": 2}, "writers": tier, "reviewers": tier, "deciders": tier},
    }), encoding="utf-8")
    flags = ["--launcher", str(stub), "--over-cap-ok"]
    summary = tmp_path / "chain-out" / "final" / "SUMMARY.md"

    assert run_chain.main(["run", str(config), *flags]) == 6
    assert "1 failed agent;" in summary.read_text(encoding="utf-8")

    assert run_chain.main(["run", str(config), "w4", *flags]) == 6
    assert "1 failed agent;" in summary.read_text(encoding="utf-8")


def test_runs_without_docstring(tmp_path, monkeypatch, capsys):
    source = tmp_path / "source"
    source.mkdir()
    (source / "a.md").write_text("one line\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1: be clear\n", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({
        "source_root": "source",
        "rules_file": "RULES.md",
        "workflows": [{"name": "A", "files": ["a.md"]}],
        "tiers": {name: tier for name in ("readers", "writers", "reviewers", "deciders")},
    }), encoding="utf-8")
    # python -OO strips docstrings, which leaves the module's __doc__ as None.
    monkeypatch.setattr(run_chain, "__doc__", None)

    assert run_chain.main(["dry", str(config)]) == 0
    assert "w1 readers: stub x1" in capsys.readouterr().out


def test_put_without_write_text_newline(tmp_path, monkeypatch):
    # Python 3.9's Path.write_text takes no newline=; stand in its signature for the modern one.
    def write_text_39(self, data, encoding=None, errors=None):
        with self.open("w", encoding=encoding, errors=errors) as f:
            return f.write(data)

    monkeypatch.setattr(Path, "write_text", write_text_39)
    p = tmp_path / "sub" / "x.md"
    run_chain.put(p, "a\nb\n")
    assert p.read_bytes() == b"a\nb\n"


def test_failed_swap_on_read_only_file_keeps_first_error_and_leaves_no_temp(tmp_path, monkeypatch):
    target = tmp_path / "a.md"
    target.write_bytes(b"old\n")
    target.chmod(stat.S_IREAD)

    def refuse(self, other):
        raise PermissionError("replace refused")

    monkeypatch.setattr(Path, "replace", refuse)
    try:
        with pytest.raises(PermissionError, match="replace refused"):
            run_chain.swap(target, b"new\n")
        assert [p.name for p in tmp_path.iterdir()] == ["a.md"]
        assert target.read_bytes() == b"old\n"
    finally:
        for p in tmp_path.iterdir():
            p.chmod(stat.S_IREAD | stat.S_IWRITE)


PAGE = ("# A page\n"
        "Ask the user before you start because tokens cost money.\n"
        "same line\n")


WORDS = "Ask the user before you start because"


def args(**more):
    return SimpleNamespace(**{"launcher": None, "launcher_overhead_usd": None, "bridge": None, "live_index": None, **more})


def config(tmp_path, **changes):
    src = tmp_path / "source"
    (src / "pages").mkdir(parents=True, exist_ok=True)
    (src / "pages" / "a.md").write_text(PAGE, encoding="utf-8", newline="\n")
    (tmp_path / "RULES.md").write_text("R1. A rule.\n", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    cfg = {"source_root": "source", "workflows": [{"name": "A", "files": ["pages"]}], "rules_file": "RULES.md",
           "tiers": {n: dict(tier) for n in ("readers", "writers", "reviewers", "deciders")}, "output": "out"}
    cfg.update(changes)
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp_path / "chain.json"


@pytest.mark.parametrize("jobs", ["3", 2.7, True])
def test_jobs_that_is_not_a_whole_number_is_refused(tmp_path, jobs):
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    tiers = {n: dict(tier) for n in ("readers", "writers", "reviewers", "deciders")}
    tiers["writers"]["jobs"] = jobs
    with pytest.raises(Stop) as stop:
        Chain(config(tmp_path, tiers=tiers), args())
    assert stop.value.code == 2 and "tiers.writers" in stop.value.why


def test_whole_number_jobs_is_kept_as_an_int(tmp_path):
    c = Chain(config(tmp_path), args())
    assert all(type(t["jobs"]) is int for t in c.tiers.values())


def test_badly_encoded_rules_file_is_named_as_the_rules_file(tmp_path):
    cfg = config(tmp_path)
    (tmp_path / "RULES.md").write_bytes(b"R1. caf\xe9 \xff\xfe\n")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "rules file" in stop.value.why
    assert "config is missing" not in stop.value.why


def test_source_file_error_is_not_blamed_on_the_rules_file(tmp_path, monkeypatch):
    cfg = config(tmp_path)

    def broken(self, entries):
        raise PermissionError(13, "Permission denied", "pages/a.md")
    monkeypatch.setattr(Chain, "files_of", broken)
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "rules file" not in stop.value.why
    assert "pages/a.md" in stop.value.why


@pytest.mark.parametrize("entry", [".", "**/*.md"])
def test_output_inside_the_source_root_does_not_block_a_later_run(tmp_path, entry):
    cfg = config(tmp_path, source_root=".", workflows=[{"name": "A", "files": [entry]}])
    cfg.write_text(json.dumps({k: v for k, v in json.loads(cfg.read_text(encoding="utf-8")).items() if k != "output"}),
                   encoding="utf-8")
    first = Chain(cfg, args()).slices
    # What an earlier run leaves behind in the default output folder.
    out = tmp_path / "chain-out"
    (out / "src" / "source" / "pages").mkdir(parents=True)
    (out / "src" / "source" / "pages" / "a.md").write_text(PAGE, encoding="utf-8")
    (out / "progress.json").write_text("{}", encoding="utf-8")
    (out / "w1" / "packets").mkdir(parents=True)
    (out / "w1" / "packets" / "A1-1.md").write_text("packet\n", encoding="utf-8")
    later = Chain(cfg, args()).slices
    assert later == first
    assert not [f for f in later["A1"] if f.startswith("chain-out/")]


def test_an_input_named_inside_the_output_folder_is_still_refused(tmp_path):
    cfg = config(tmp_path, source_root=".", output="out", workflows=[{"name": "A", "files": ["out/x.md"]}])
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.md").write_text("x\n", encoding="utf-8")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert "separate output folder" in stop.value.why


@pytest.mark.parametrize("entry", [".", "**/*.md"])
def test_output_folder_that_holds_real_inputs_is_still_refused(tmp_path, entry):
    # "docs" is no earlier run's output: it has no progress record, so its pages are inputs and the run must not go on.
    cfg = config(tmp_path, source_root=".", output="docs", workflows=[{"name": "A", "files": [entry]}])
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("a real input\n", encoding="utf-8")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "separate output folder" in stop.value.why


@pytest.mark.parametrize("output", ["source", "."])
def test_output_that_is_or_holds_the_source_root_gets_the_output_folder_message(tmp_path, output):
    cfg = config(tmp_path, output=output)
    # Even with a progress record there: the root is never inside its own output.
    (tmp_path / output / "progress.json").write_text("{}", encoding="utf-8")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "separate output folder" in stop.value.why


@pytest.mark.parametrize("entry", ["{root}/docs/*.md", "/docs/*.md"])
def test_absolute_pattern_is_a_config_error_not_a_traceback(tmp_path, entry):
    # {root} is absolute on every system; "C:/docs" would be a relative pattern on POSIX.
    entry = entry.format(root=tmp_path.resolve().as_posix())
    assert os.path.isabs(entry) or entry.startswith("/")
    cfg = config(tmp_path, workflows=[{"name": "A", "files": [entry]}])
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "bad value" in stop.value.why


def test_pattern_that_also_matches_a_folder_takes_only_the_files(tmp_path):
    cfg = config(tmp_path, workflows=[{"name": "A", "files": ["pages/*"]}])
    (tmp_path / "source" / "pages" / "sub").mkdir()
    (tmp_path / "source" / "pages" / "sub" / "deep.md").write_text("deep\n", encoding="utf-8")
    assert Chain(cfg, args()).slices == {"A1": ["pages/a.md"]}


def started(tmp_path):
    c = Chain(config(tmp_path), args())
    c.snapshot(fresh=True)
    (c.out / "w1" / "packets").mkdir(parents=True)
    (c.out / "w1" / "packets" / "A1-1.md").write_text("packet\n", encoding="utf-8")
    (c.out / "progress.json").write_text(json.dumps({"inputs": c.inputs(c.snap), "completed": {"w1": "0" * 64}}),
                                         encoding="utf-8")
    return c


def test_missing_file_of_a_completed_stage_reads_as_incomplete(tmp_path):
    c = started(tmp_path)          # w1 is recorded, but picks.json and results.jsonl are gone
    with pytest.raises(Stop) as stop:
        c.checked(["w1"])
    assert stop.value.code == 2 and "incomplete or changed w1" in stop.value.why


def test_missing_snapshot_file_reads_as_changed(tmp_path):
    c = started(tmp_path)
    (c.snap / "pages" / "a.md").unlink()
    with pytest.raises(Stop) as stop:
        c.checked(["w1"])
    assert stop.value.code == 2 and "Start from w1" in stop.value.why


@pytest.mark.parametrize("ch", ["\u2028", "\u2029", "\x85"])
def test_receipt_with_a_raw_line_separator_stays_one_receipt(tmp_path, ch):
    p = tmp_path / "results.jsonl"
    row = {"packet": "A.md", "ok": False, "error": f"first{ch}second"}
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\r\n\r\n" + json.dumps({"packet": "B.md"}) + "\n")
    assert Chain.receipts(p) == [row, {"packet": "B.md"}]


def test_failed_w4_launch_prints_the_launch_log_tail(tmp_path, capsys):
    stub = tmp_path / "boom.py"
    stub.write_text("import sys\nprint('LAUNCHER BOOM 4711')\nsys.exit(1)\n", encoding="utf-8")
    c = Chain(config(tmp_path), args(launcher=str(stub), launcher_overhead_usd=0.0))
    (c.out / "w4" / "packets").mkdir(parents=True)
    (c.out / "w4" / "packets" / "A.md").write_text("packet\n", encoding="utf-8")
    c.progress = {"attempt": "1", "inputs": None, "completed": {}}
    with pytest.raises(Stop) as stop:
        c.oneshot("w4", 1)
    assert stop.value.code == 4 and "incomplete deciders: A" in stop.value.why
    assert "LAUNCHER BOOM 4711" in capsys.readouterr().out


def test_launch_log_that_is_gone_keeps_the_incomplete_deciders_message(tmp_path, monkeypatch):
    stub = tmp_path / "boom.py"
    stub.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    c = Chain(config(tmp_path), args(launcher=str(stub), launcher_overhead_usd=0.0))
    (c.out / "w4" / "packets").mkdir(parents=True)
    (c.out / "w4" / "packets" / "A.md").write_text("packet\n", encoding="utf-8")
    c.progress = {"attempt": "1", "inputs": None, "completed": {}}
    real = Chain.receipts

    def log_removed(path):          # a cleaner takes the log between the launch and the report
        (c.out / "w4" / "launch.log").unlink(missing_ok=True)
        return real(path)
    monkeypatch.setattr(Chain, "receipts", staticmethod(log_removed))
    with pytest.raises(Stop) as stop:
        c.oneshot("w4", 1)
    assert stop.value.code == 4 and "incomplete deciders: A" in stop.value.why


def local(tmp_path, page):
    c = Chain(config(tmp_path), args())
    c.snap.mkdir(parents=True)
    (c.snap / "pages").mkdir()
    (c.snap / "pages" / "a.md").write_text(page, encoding="utf-8", newline="\n")
    return c


@pytest.mark.parametrize("int_limit", [True, False])
def test_line_field_with_thousands_of_digits_drops_the_pick(tmp_path, int_limit):
    c = local(tmp_path, PAGE)
    # Python 3.10 has no limit on int(): with it lifted here, the pick must be dropped all the same.
    lift = not int_limit and hasattr(sys, "set_int_max_str_digits")
    before = sys.get_int_max_str_digits() if lift else None
    if lift:
        sys.set_int_max_str_digits(0)
    try:
        got = c.locate("A1", "pages/a.md", "9" * 5000, WORDS)
    finally:
        if lift:
            sys.set_int_max_str_digits(before)
    assert got is None
    assert c.locate("A1", "pages/a.md", "2", WORDS) == ("pages/a.md", 2)


def test_pick_with_no_line_number_and_two_places_is_dropped(tmp_path):
    c = local(tmp_path, PAGE + "filler\n" * 6 + "Ask the user before you start because it is polite.\n")
    assert c.locate("A1", "pages/a.md", "none", WORDS) is None
    # One place only: the words alone are enough.
    assert c.locate("A1", "pages/a.md", "none", "because tokens cost money") == ("pages/a.md", 2)
    # A number still pins the nearer place.
    assert c.locate("A1", "pages/a.md", "9", WORDS) == ("pages/a.md", 10)


def bridged(tmp_path):
    c = Chain.__new__(Chain)
    c.args = SimpleNamespace(bridge=str(tmp_path / "bridge.py"), live_index=str(tmp_path / "live"))
    c.bridge_failures = []
    return c


def says(text, code):
    def call(index, path, payload):
        print(text)
        sys.exit(code)
    return SimpleNamespace(call=call)


def test_busy_holder_in_process_drops_the_pick_and_goes_on(tmp_path):
    c = bridged(tmp_path)
    busy = says(json.dumps({"live": True, "busy": True, "note": "the holder did not answer in time; ask again"}), 3)
    assert c.confirm_in_process(busy, "pages/a.md", 2, WORDS) is False
    assert [(f["path"], f["line"]) for f in c.bridge_failures] == [("pages/a.md", 2)]
    assert "timed out" in c.bridge_failures[0]["reason"]


def test_answer_that_comes_after_120_s_is_dropped_as_by_process(tmp_path, monkeypatch):
    c = bridged(tmp_path)
    clock = iter([1000.0, 1130.0])
    monkeypatch.setattr(run_chain.time, "monotonic", lambda: next(clock, 1130.0))
    late = SimpleNamespace(call=lambda index, path, payload: {"confirmed": True})
    assert c.confirm_in_process(late, "pages/a.md", 2, WORDS) is False
    assert len(c.bridge_failures) == 1 and "timed out" in c.bridge_failures[0]["reason"]


def test_answer_in_time_is_still_taken(tmp_path):
    c = bridged(tmp_path)
    quick = SimpleNamespace(call=lambda index, path, payload: {"confirmed": True})
    assert c.confirm_in_process(quick, "pages/a.md", 2, WORDS) is True and c.bridge_failures == []


def test_index_that_is_not_live_still_stops_the_run(tmp_path):
    c = bridged(tmp_path)
    with pytest.raises(Stop) as stop:
        c.confirm_in_process(says(json.dumps({"live": False, "note": "no LIVE.json"}), 3), "pages/a.md", 2, WORDS)
    assert stop.value.code == 5 and c.bridge_failures == []


def test_words_with_a_nul_drop_the_pick_by_process(tmp_path):
    c = bridged(tmp_path)
    Path(c.args.bridge).write_text("print('CONFIRMED')\n", encoding="utf-8")
    assert c.confirm_by_process("pages/a.md", 2, "words with a \0 nul inside them") is False
    assert len(c.bridge_failures) == 1 and "could not start" in c.bridge_failures[0]["reason"]


def test_bridge_that_cannot_start_drops_the_pick(tmp_path, monkeypatch):
    c = bridged(tmp_path)

    def too_long(*a, **k):
        raise OSError(206, "The filename or extension is too long")
    monkeypatch.setattr(run_chain.subprocess, "run", too_long)
    assert c.confirm_by_process("pages/a.md", 2, WORDS) is False
    assert len(c.bridge_failures) == 1 and "could not start" in c.bridge_failures[0]["reason"]


NAMES = ["a.md", "b.md"]
EDIT = {"id": "F1", "path": "a.md", "line": "2", "rule": "R1", "why": "w", "before": "step one", "after": "step 1"}


def make(tmp_path, monkeypatch, done=True):
    """A chain over two small files; with `done`, real progress for the real `checked`, one decided edit in final/."""
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    src, target = tmp_path / "plugins", tmp_path / "worktree"
    for folder in (src, target):
        folder.mkdir()
        for n in NAMES:
            (folder / n).write_bytes(b"intro\nstep one\nend\n")
    (tmp_path / "RULES.md").write_bytes(b"R1 be clear\n")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = tmp_path / "chain.json"
    cfg.write_text(json.dumps({"source_root": "plugins", "rules_file": "RULES.md", "output": "chain-out",
                               "workflows": [{"name": "A", "files": NAMES}],
                               "tiers": {t: tier for t in run_chain.TIER_OF.values()}}), encoding="utf-8")
    chain = run_chain.Chain(str(cfg), argparse.Namespace(launcher=None, launcher_overhead_usd=None, bridge=None))
    chain.snapshot(fresh=True)
    out = chain.out
    if done:
        for s in run_chain.STAGES:
            (out / s / "packets").mkdir(parents=True)
        run_chain.dump(out / "w1/picks.json", {})
        run_chain.dump(out / "w2/edits.json", {})
        run_chain.dump(out / "final/A-edits.json", {"edits": [EDIT], "dropped": []})
        run_chain.put(out / "final/A-FINAL.md", "kept 1\n")
        run_chain.put(out / "final/attempt.txt", "1")
        fp = {s: chain.fingerprint(s) for s in [*run_chain.STAGES, "final"]}
        run_chain.dump(out / "progress.json", {"attempt": "1", "inputs": chain.inputs(chain.snap), "completed": fp})
    return chain, cfg, target


def at_w4(chain, monkeypatch, dropped=()):
    """Ready to call w4() alone: the writers' edits are on disk and no decider is started."""
    run_chain.dump(chain.out / "w2/edits.json",
                   {s: {"edits": [], "dropped": list(dropped), "notes": []} for s in chain.slices})
    chain.progress = {"attempt": "1", "completed": {}}
    monkeypatch.setattr(chain, "checked", lambda stages: {"attempt": "1"})
    monkeypatch.setattr(chain, "oneshot", lambda stage, n: None)


def test_empty_header_field_does_not_swallow_the_next_line(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    block = "=== EDIT\nid:\npath: a.md\nline: 2\nrule:\nwhy: because\n--- before\nstep one\n--- after\nstep 1\n=== END\n"
    good, dropped = chain.parse_edits(block, NAMES, "T")
    assert dropped == []          # the old code drops it: `id:` took "path: a.md", so no path was left
    assert [(e["id"], e["path"], e["rule"], e["why"]) for e in good] == [("T-01", "a.md", "", "because")]


def test_rerun_of_w1_moves_old_bridge_failures_aside(tmp_path, monkeypatch):
    # Characterization: begin() already archives w1/ before w1 runs again, so no old list stays beside new picks.
    chain, _, _ = make(tmp_path, monkeypatch)
    run_chain.dump(chain.out / "w1/bridge_failures.json", [{"reason": "old"}])
    chain.begin("w1")
    assert not (chain.out / "w1/bridge_failures.json").exists()
    assert len(list((chain.out / "previous").glob("*/w1/bridge_failures.json"))) == 1


def test_marker_line_quoted_in_an_edit_does_not_lose_the_report(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    at_w4(chain, monkeypatch, dropped=[{**EDIT, "dropped": "x"}])
    reply = ("=== EDIT\nid: F1\npath: a.md\nline: 2\nrule: R1\nwhy: w\n--- before\nstep one\n--- after\n"
             "step 1\n=== FINAL\n=== END\n=== FINAL\nkept 1, changed 0\n")
    monkeypatch.setattr(chain, "answer", lambda stage, stem: reply)
    chain.w4()                    # the old code stops here with code 4: three parts, not two
    assert (chain.out / "final/A-FINAL.md").read_text(encoding="utf-8") == "kept 1, changed 0\n"
    edits = chain.load("final/A-edits.json")["edits"]
    assert [e["after"] for e in edits] == ["step 1\n=== FINAL"]


@pytest.mark.parametrize("reply", ["no marker at all\n", "edits\n=== FINAL\n   \n"])
def test_reply_without_a_report_still_stops(tmp_path, monkeypatch, reply):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    at_w4(chain, monkeypatch, dropped=[{**EDIT, "dropped": "x"}])
    monkeypatch.setattr(chain, "answer", lambda stage, stem: reply)
    with pytest.raises(run_chain.Stop) as stop:
        chain.w4()
    assert stop.value.code == 4 and "final report" in stop.value.why


def test_final_that_cannot_be_moved_into_place_is_a_stop(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    at_w4(chain, monkeypatch)
    # A real refusal on Windows: the move cannot replace a folder that holds a file.
    run_chain.put(chain.out / "final/held.txt", "held")
    with pytest.raises(run_chain.Stop) as stop:     # the old code lets the OSError out
        chain.w4()
    assert stop.value.code == 4 and "final" in stop.value.why
    assert (chain.out / "w4/decisions/A-FINAL.md").is_file()


@pytest.mark.parametrize("error", [OSError("disk full"), KeyError("id"), KeyboardInterrupt()])
def test_spend_is_reported_when_a_stage_dies_without_a_stop(tmp_path, monkeypatch, error):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)

    def w1():
        chain.spend.append(dict(agents=2, answered=1, probes=0, reported_usd=0.25, unknown=1))
        raise error

    monkeypatch.setattr(chain, "w1", w1)
    with pytest.raises(type(error)) as raised:
        chain.run_stages("w1", ["w1"])
    assert raised.value is error                    # the same error still reaches the caller
    text = (chain.out / "STOPPED.md").read_text(encoding="utf-8")   # the old code writes no STOPPED.md
    assert "0.250000 dollars reported" in text and type(error).__name__ in text
    assert not (chain.out / "final/SUMMARY.md").exists()


def test_a_report_that_cannot_be_written_does_not_hide_the_error(tmp_path, monkeypatch):
    chain, _, _ = make(tmp_path, monkeypatch, done=False)
    error = OSError("disk full")

    def w1():
        raise error

    def full(*a, **k):
        raise OSError("still full")

    monkeypatch.setattr(chain, "w1", w1)
    monkeypatch.setattr(chain, "summary", full)
    with pytest.raises(OSError) as raised:
        chain.run_stages("w1", ["w1"])
    assert raised.value is error


def test_apply_waits_its_turn_on_the_output_folder(tmp_path, monkeypatch, capsys):
    chain, cfg, target = make(tmp_path, monkeypatch)
    argv = ["apply", str(cfg), "--target", str(target)]
    with run_chain.only_run(chain.out):             # another run or apply holds the folder
        assert run_chain.main(argv) == 2            # the old code applies beside it and returns 0
        assert "another run is using the output folder" in capsys.readouterr().err
        assert (target / "a.md").read_bytes() == b"intro\nstep one\nend\n"
        assert not (chain.out / "final/applied.json").exists()
    assert run_chain.main(argv) == 0
    assert (target / "a.md").read_bytes() == b"intro\nstep 1\nend\n"


def test_unreadable_old_report_does_not_hide_what_was_applied(tmp_path, monkeypatch, capsys):
    chain, cfg, target = make(tmp_path, monkeypatch)
    (chain.out / "final/APPLY.md").write_bytes(b"# Applied to caf\xe9\n")   # cp1252, not UTF-8
    assert run_chain.main(["apply", str(cfg), "--target", str(target)]) == 0   # the old code exits 2 here
    io = capsys.readouterr()
    assert "1 applied, 0 not" in io.out
    assert "APPLY.md" in io.err and "invalid or incomplete run data" not in io.err
    assert (target / "a.md").read_bytes() == b"intro\nstep 1\nend\n"
    assert (chain.out / "final/APPLY.md").read_bytes() == b"# Applied to caf\xe9\n"


GUIDE = (SCRIPTS.parent / "references/chains.md").read_text(encoding="utf-8")


def line_with(words):
    found = [x for x in GUIDE.splitlines() if words in x]
    assert len(found) == 1, f"{len(found)} guide lines hold {words!r}"
    return found[0]


def job(tmp_path, monkeypatch, body, edit):
    monkeypatch.delenv("RUN_CHAIN_LAUNCHER", raising=False)
    src, target = tmp_path / "plugins", tmp_path / "worktree"
    for folder in (src, target):
        folder.mkdir()
        (folder / "a.md").write_bytes(body)
    (tmp_path / "RULES.md").write_bytes(b"R1 be clear\n")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    cfg = tmp_path / "chain.json"
    cfg.write_text(json.dumps({"source_root": "plugins", "rules_file": "RULES.md", "output": "chain-out",
                               "workflows": [{"name": "A", "files": ["a.md"]}],
                               "tiers": {t: tier for t in run_chain.TIER_OF.values()}}), encoding="utf-8")
    # Real progress for the real `checked`: every stage is fingerprinted by the chain itself.
    chain = run_chain.Chain(str(cfg), argparse.Namespace(launcher=None, launcher_overhead_usd=None))
    chain.snapshot(fresh=True)
    out = chain.out
    for s in run_chain.STAGES:
        (out / s / "packets").mkdir(parents=True)
    run_chain.dump(out / "w1/picks.json", {})
    run_chain.dump(out / "w2/edits.json", {})
    edits = [{"id": "F1", "path": "a.md", "line": "1", "rule": "R1", "why": "w", **edit}]
    run_chain.dump(out / "final/A-edits.json", {"edits": edits, "dropped": []})
    run_chain.put(out / "final/A-FINAL.md", "kept 1\n")
    run_chain.put(out / "final/attempt.txt", "1")
    done = {s: chain.fingerprint(s) for s in [*run_chain.STAGES, "final"]}
    run_chain.dump(out / "progress.json", {"attempt": "1", "inputs": chain.inputs(chain.snap), "completed": done})
    return out, target / "a.md", ["apply", str(cfg), "--target", str(target)]


def test_repeat_after_a_hand_edit_puts_a_skipped_edit_in_a_second_place(tmp_path, monkeypatch):
    out, f, argv = job(tmp_path, monkeypatch, b"step one\nmid\nstep one\n",
                       {"before": "step one", "after": "step 1"})
    assert run_chain.main(argv) == 1
    assert "NOT APPLIED  F1  a.md" in (out / "final/APPLY.md").read_text(encoding="utf-8")
    f.write_bytes(b"step 1\nmid\nstep one\n")          # the user puts the skipped edit in by hand
    assert run_chain.main(argv) == 0
    assert f.read_bytes() == b"step 1\nmid\nstep 1\n"  # one decision, now in two places


def test_repeat_without_the_record_applies_an_edit_twice(tmp_path, monkeypatch):
    out, f, argv = job(tmp_path, monkeypatch, b"intro\nend\n", {"before": "end", "after": "end\nmore"})
    assert run_chain.main(argv) == 0
    assert run_chain.main(argv) == 0                   # with the record: left alone
    assert f.read_bytes() == b"intro\nend\nmore\n"
    assert "already in   F1  a.md" in (out / "final/APPLY.md").read_text(encoding="utf-8")
    (out / "final/applied.json").unlink()
    assert run_chain.main(argv) == 0
    assert f.read_bytes() == b"intro\nend\nmore\nmore\n"


def test_guide_sends_both_cases_and_a_new_run_to_a_fresh_copy():
    line = line_with("A repeated `apply` on the same target")
    assert "`final/applied.json`" in line and "`already in`" in line
    rule = line[line.index("fresh copy"):]
    for case in ("is lost", "edited by hand", "new `run`"):
        assert case in rule, case


def test_guide_names_what_the_code_prints_and_a_heading_that_exists():
    row = line_with("| 1 | `apply` skipped")
    assert "`NOT APPLIED`" in row and "`final/APPLY.md`" in row
    code = Path(run_chain.__file__).read_text(encoding="utf-8")
    assert 'f"NOT APPLIED  ' in code and 'f"already in   ' in code
    heads = {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in re.findall(r"^#+ (.+)$", GUIDE, re.M)}
    links = re.findall(r"\]\(#([^)]+)\)", GUIDE)
    assert "control-cost" in links and set(links) <= heads


CHAIN = SCRIPTS / "run_chain.py"


# A name after author or owner in the forms Python files use: __author__ = "Name", author: 'Name', # Author: Name.
# Only the keyword ignores case; the name must still start with a capital, so prose such as "the owner: any" passes.
PERSON = re.compile(r"""(?i:author|owner)_*\s*[:=]\s*["']?[A-Z][a-z]+""")


# The stub launcher: takes run_oneshot.py's flags, logs them, and writes one answer for each packet.
CHAIN_STUB = r'''
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
val = lambda f: a[a.index(f) + 1]
packets, out = Path(val("--packets-dir")), Path(val("--out-dir"))
stage = out.parent.name
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"stage": stage, "argv": a}) + "\n")
answers = json.loads(Path(os.environ["STUB_ANSWERS"]).read_text(encoding="utf-8"))
out.mkdir(parents=True, exist_ok=True)
for p in sorted(packets.glob("*.md")):
    (out / (p.stem + ".answer.md")).write_text(answers.get(stage + "/" + p.stem, "DONE 0"), encoding="utf-8")
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"packet": str(p), "ok": True, "cost_usd": 0.01}) + "\n")
'''


# The stub bridge: logs its arguments; confirms only words holding "not on that line" (which the script's own
# check would throw out), so a pick that gets through proves the bridge ruled.
CHAIN_BRIDGE = r'''
import json, os, sys
with open(os.environ["STUB_BRIDGE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
print("CONFIRMED on that exact line: ok" if "not on that line" in sys.argv[-1] else "NOT CONFIRMED: no")
'''


CHAIN_PAGE = ("# A page\n"
        "Ask the user before you start because tokens cost money.\n"
        "same line\n"
        "same line\n"
        "The end of the page is here.\n")


GOOD_PICK = "PICK @@ pages/a.md @@ 2 @@ Ask the user before you start because @@ R1 @@ asks for no reason"
BAD_PICK = "PICK @@ pages/a.md @@ 2 @@ these words are not on that line at all @@ R1 @@ made up"


def edit(before, after, eid=None):
    head = f"id: {eid}\n" if eid else ""
    return f"=== EDIT\n{head}path: pages/a.md\nline: 2\nrule: R1\nwhy: because\n--- before\n{before}\n--- after\n{after}\n=== END\n"


ANSWERS = {
    "w1/A1-1": GOOD_PICK + "\n" + BAD_PICK + "\nDONE 2",
    "w2/A1": edit("Ask the user before you start because tokens cost money.", "Start.") + edit("same line", "other line")
             + "DONE 2 edits, 0 notes",
    "w3/A-1": "REVIEW @@ E-A1-01 @@ ACCEPT @@ fine\nDONE.",
    "w3/A-2": "REVIEW @@ E-A1-01 @@ ACCEPT @@ fine\nDONE.",
    "w4/A": edit("Ask the user before you start because tokens cost money.", "Start now.", "E-A1-01")
            + "\n=== FINAL\nkept 1, changed 1, dropped 1, added 0\n",
}


@pytest.fixture
def job_chain(tmp_path):
    src = tmp_path / "source"
    (src / "pages").mkdir(parents=True)
    (src / "pages" / "a.md").write_text(CHAIN_PAGE, encoding="utf-8", newline="\n")
    (tmp_path / "RULES.md").write_text("R1. Do not ask before starting only because of cost.\n", encoding="utf-8")
    (tmp_path / "stub_launcher.py").write_text(CHAIN_STUB, encoding="utf-8")
    (tmp_path / "stub_bridge.py").write_text(CHAIN_BRIDGE, encoding="utf-8")
    (tmp_path / "answers.json").write_text(json.dumps(ANSWERS), encoding="utf-8")
    cfg = {
        "source_root": "source",
        "workflows": [{"name": "A", "files": ["pages"]}],
        "rules_file": "RULES.md",
        "tiers": {
            "readers": {"model": "haiku", "lenses": 2, "jobs": 2, "budget_usd": 0.1},
            "writers": {"model": "sonnet", "jobs": 1, "budget_usd": 0.1},
            "reviewers": {"model": "opus", "lenses": 2, "jobs": 2, "budget_usd": 0.1},
            "deciders": {"model": "opus", "jobs": 1, "budget_usd": 0.1, "effort": "medium"},
        },
        "output": "out",
    }
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp_path


def run(job, *args, cfg_name="chain.json"):
    env = {**os.environ, "PYTHONUTF8": "1", "STUB_LOG": str(job / "launch.log"),
           "STUB_ANSWERS": str(job / "answers.json"), "STUB_BRIDGE_LOG": str(job / "bridge.log")}
    cmd = [sys.executable, str(CHAIN), *args[:1], str(job / cfg_name), *args[1:],
           "--launcher", str(job / "stub_launcher.py")]
    r = subprocess.run(cmd, check=False, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
                       stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def launches(job):
    p = job / "launch.log"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_help_has_two_examples():
    # UTF-8 both ways, as in run(): a help character outside the Windows code page must not decide this test
    r = subprocess.run(check=False, args=[sys.executable, str(CHAIN), "--help"], capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=60)
    assert r.returncode == 0
    assert len(re.findall(r"(?m)^\s+python run_chain\.py ", r.stdout)) >= 2
    examples = [line for line in r.stdout.splitlines() if "run_chain.py run " in line and "--bridge" in line]
    assert examples and all(" w1 " in line and "--live-index" in line for line in examples)


def test_over_the_cap_starts_nothing_and_exits_3(job_chain):
    cfg = json.loads((job_chain / "chain.json").read_text(encoding="utf-8"))
    for t in cfg["tiers"].values():
        t["budget_usd"] = 1          # 2 + 1 + 2 + 1 agents at 1 each: 6, over the default cap of 5
    (job_chain / "big.json").write_text(json.dumps(cfg), encoding="utf-8")
    code, out = run(job_chain, "run", cfg_name="big.json")
    assert code == 3, out
    assert "cap" in out
    assert launches(job_chain) == []
    assert not (job_chain / "out" / "w1").exists()
    code, out = run(job_chain, "run", "--over-cap-ok", cfg_name="big.json")
    assert code == 0, out
    assert [l["stage"] for l in launches(job_chain)] == ["w1", "w2", "w3", "w4"]


def test_a_raised_cap_lets_it_run(job_chain):
    cfg = json.loads((job_chain / "chain.json").read_text(encoding="utf-8"))
    for t in cfg["tiers"].values():
        t["budget_usd"] = 1
    (job_chain / "big.json").write_text(json.dumps(cfg), encoding="utf-8")
    code, out = run(job_chain, "run", "--cap-usd", "6", cfg_name="big.json")
    assert code == 3 and launches(job_chain) == [] and "6.20" in out
    code, out = run(job_chain, "run", "--cap-usd", "6.20", cfg_name="big.json")
    assert code == 0, out


def test_every_agent_goes_through_the_launcher_with_low_effort_by_default(job_chain):
    code, out = run(job_chain, "run")
    assert code == 0, out
    rows = {l["stage"]: l["argv"] for l in launches(job_chain)}
    assert set(rows) == {"w1", "w2", "w3", "w4"}
    for stage in ("w1", "w2", "w3"):
        assert rows[stage][rows[stage].index("--effort") + 1] == "low"
    assert rows["w4"][rows["w4"].index("--effort") + 1] == "medium"
    assert rows["w1"][rows["w1"].index("--model") + 1] == "haiku"
    assert rows["w1"][rows["w1"].index("--budget-usd") + 1] == "0.1"


def test_a_pick_with_wrong_words_is_thrown_out(job_chain):
    code, out = run(job_chain, "run")
    assert code == 0, out
    picks = json.loads((job_chain / "out" / "w1" / "picks.json").read_text(encoding="utf-8"))
    assert [p["words"] for p in picks["A1"]] == ["Ask the user before you start because"]
    summary = (job_chain / "out" / "final" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "2 handed back, 1 confirmed" in summary


def test_an_edit_whose_before_is_there_twice_is_thrown_out(job_chain):
    code, out = run(job_chain, "run")
    assert code == 0, out
    edits = json.loads((job_chain / "out" / "w2" / "edits.json").read_text(encoding="utf-8"))["A1"]
    assert [e["before"] for e in edits["edits"]] == ["Ask the user before you start because tokens cost money."]
    assert [e["before"] for e in edits["dropped"]] == ["same line"]
    assert "2 times" in edits["dropped"][0]["dropped"]


def test_apply_changes_the_target_and_reports(job_chain):
    code, out = run(job_chain, "run")
    assert code == 0, out
    target = job_chain / "target"
    shutil.copytree(job_chain / "source", target)
    code, out = run(job_chain, "apply", "--target", str(target))
    assert code == 0, out
    assert (target / "pages" / "a.md").read_text(encoding="utf-8") == CHAIN_PAGE.replace(
        "Ask the user before you start because tokens cost money.", "Start now.")
    assert (job_chain / "source" / "pages" / "a.md").read_text(encoding="utf-8") == CHAIN_PAGE
    report = (job_chain / "out" / "final" / "APPLY.md").read_text(encoding="utf-8")
    assert "applied" in report and "E-A1-01" in report and "pages/a.md" in report
    assert "1 applied, 0 not" in out


def test_apply_reports_an_edit_that_no_longer_fits(job_chain):
    code, out = run(job_chain, "run")
    assert code == 0, out
    target = job_chain / "target"
    shutil.copytree(job_chain / "source", target)
    (target / "pages" / "a.md").write_text("changed since\n", encoding="utf-8")
    code, out = run(job_chain, "apply", "--target", str(target))
    assert code == 1, out
    assert "NOT APPLIED" in (job_chain / "out" / "final" / "APPLY.md").read_text(encoding="utf-8")


def test_the_bridge_is_used_when_given(job_chain):
    live = job_chain / "live"
    live.mkdir()
    code, out = run(job_chain, "run", "w1", "--live-index", str(live), "--bridge", str(job_chain / "stub_bridge.py"))
    assert code == 0, out
    calls = [json.loads(l) for l in (job_chain / "bridge.log").read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    assert all(c[:3] == [str(live), "confirm", "pages/a.md"] and c[3] == "2" for c in calls)
    picks = json.loads((job_chain / "out" / "w1" / "picks.json").read_text(encoding="utf-8"))
    # The stub bridge reverses the script's own verdict, so only its pick is kept.
    assert [p["words"] for p in picks["A1"]] == ["these words are not on that line at all"]


def test_the_bridge_needs_the_live_index_too(job_chain):
    code, out = run(job_chain, "run", "--bridge", str(job_chain / "stub_bridge.py"))
    assert code == 2, out
    assert launches(job_chain) == []


def test_dry_starts_nothing_and_names_the_launcher_beside_the_script(job_chain):
    env = {**os.environ, "PYTHONUTF8": "1"}
    r = subprocess.run(check=False, args=[sys.executable, str(CHAIN), "dry", str(job_chain / "chain.json")], capture_output=True, text=True,
                       encoding="utf-8", env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert str(SCRIPTS / "run_oneshot.py") in r.stdout
    assert "6 agents" in r.stdout
    assert not (job_chain / "out" / "w1").exists()


def test_dry_leaves_no_snapshot_and_rerun_reads_changes(job_chain):
    assert run(job_chain, "dry")[0] == 0
    assert not (job_chain/"out").exists()
    assert run(job_chain, "run")[0] == 0
    (job_chain/"source/pages/a.md").write_text("Fresh source\n")
    assert run(job_chain, "run")[0] == 0
    assert "Fresh source" in (job_chain/"out/w1/packets/A1-1.md").read_text()
    # 4 stages, then 3: on the fresh source the writer's edit no longer fits, so no reviewer is started.
    assert [json.loads(l)["stage"] for l in (job_chain/"out/spend.jsonl").read_text().splitlines()] == [
        "w1", "w2", "w3", "w4", "w1", "w2", "w4"]
    assert "# REVIEW 1\n(no reviewer was started" in (job_chain/"out/w4/packets/A.md").read_text()
    assert len(list((job_chain/"out/previous").glob("*/w1/answers/results.jsonl"))) == 1


def test_all_failed_stops_before_next_tier(job_chain):
    stub = CHAIN_STUB.replace('"ok": True', '"ok": False') + '\nsys.exit(10)\n'
    (job_chain/'stub_launcher.py').write_text(stub)
    code, out = run(job_chain, 'run')
    assert code == 4 and "no successful answers" in out
    assert [r['stage'] for r in launches(job_chain)] == ['w1']
    assert not (job_chain/'out/final/A-FINAL.md').exists()


def test_only_successful_readers_contribute_to_partial_run(job_chain):
    stub = CHAIN_STUB.replace('"ok": True', '"ok": p.stem != "A1-1"') + '\nif stage=="w1": sys.exit(10)\n'
    (job_chain/'stub_launcher.py').write_text(stub)
    code, out = run(job_chain, 'run')
    assert code == 6, out     # the chain still runs to its end, but a failed reader is not a clean pass
    assert json.loads((job_chain/'out/w1/picks.json').read_bytes()) == {'A1': []}
    assert len(launches(job_chain)) == 4


def test_failed_decider_is_not_a_blank_success(job_chain):
    stub = CHAIN_STUB.replace('"ok": True', '"ok": stage != "w4"') + '\nif stage=="w4": sys.exit(10)\n'
    (job_chain/'stub_launcher.py').write_text(stub)
    assert run(job_chain, 'run')[0] == 4
    assert not (job_chain/'out/final/A-FINAL.md').exists()


def two_workflows(job):
    config = json.loads((job / "chain.json").read_text())
    (job / "source/b.md").write_text(CHAIN_PAGE)
    config["workflows"].append({"name": "B", "files": ["b.md"]})
    (job / "chain.json").write_text(json.dumps(config))
    (job / "answers.json").write_text(json.dumps({
        **ANSWERS, "w2/B1": ANSWERS["w2/A1"].replace("pages/a.md", "b.md"),
        "w4/B": ANSWERS["w4/A"].replace("pages/a.md", "b.md")
    }))
    shutil.copytree(job / "source", job / "target")


def test_partial_deciders_leave_no_publication_even_when_failed_text_looks_valid(job_chain):
    two_workflows(job_chain)
    stub = CHAIN_STUB.replace('"ok": True', '"ok": p.stem != "B"') + '\nif stage=="w4": sys.exit(10)\n'
    (job_chain / "stub_launcher.py").write_text(stub)
    rc, text = run(job_chain, "run")
    # the whole line: one capital B is in every packet name and path
    assert rc == 4 and re.search(r"(?m)^run_chain: incomplete deciders: B$", text), text
    assert not list((job_chain / "out/final").glob("*-edits.json"))
    assert run(job_chain, "apply", "--target", str(job_chain / "target"))[0] != 0
    assert (job_chain / "target/pages/a.md").read_text() == CHAIN_PAGE


@pytest.mark.parametrize("bad", ["", "interrupted", "=== FINAL\n  "])
def test_missing_or_incomplete_decision_is_not_approval(job_chain, bad):
    (job_chain / "answers.json").write_text(json.dumps({**ANSWERS, "w4/A": bad}))
    assert run(job_chain, "run")[0] == 4
    assert not (job_chain / "out/final/A-edits.json").exists()


def test_apply_preflights_every_workflow_before_first_write(job_chain):
    two_workflows(job_chain)
    assert run(job_chain, "run")[0] == 0
    (job_chain / "out/final/B-edits.json").write_text('{"edits": []}')
    assert run(job_chain, "apply", "--target", str(job_chain / "target"))[0] != 0
    assert (job_chain / "target/pages/a.md").read_text() == CHAIN_PAGE


def test_failed_resume_archives_downstream_and_refuses_old_final(job_chain):
    two_workflows(job_chain)
    assert run(job_chain, "run")[0] == 0
    (job_chain / "stub_launcher.py").write_text(CHAIN_STUB + "\nif stage == 'w2': sys.exit(12)\n")
    assert run(job_chain, "run", "w2")[0] == 4
    old, = (job_chain / "out/previous").glob("*/final")
    assert (old.parent / "w4/answers/A.answer.md").is_file()
    assert not (job_chain / "out/w4").exists()
    shutil.copytree(old, job_chain / "out/final", dirs_exist_ok=True)
    assert run(job_chain, "apply", "--target", str(job_chain / "target"))[0] != 0
    assert run(job_chain, "run", "w4")[0] != 0
    assert len(launches(job_chain)) == 5
    assert (job_chain / "target/pages/a.md").read_text() == CHAIN_PAGE
    (job_chain / "stub_launcher.py").write_text(CHAIN_STUB)
    assert run(job_chain, "run", "w2")[0] == 0
    assert run(job_chain, "apply", "--target", str(job_chain / "target"))[0] == 0
    assert "Start now." in (job_chain / "target/b.md").read_text()


def test_interruption_before_old_final_moves_already_blocks_apply(job_chain, monkeypatch):
    two_workflows(job_chain)
    assert run(job_chain, "run")[0] == 0
    spec = importlib.util.spec_from_file_location("chain_trial", CHAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    old = job_chain / "out/final"
    rename = Path.rename

    def interrupt(path, target):
        if path == old:
            raise KeyboardInterrupt
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", interrupt)
    with pytest.raises(KeyboardInterrupt):
        module.main(["run", str(job_chain / "chain.json"), "w4", "--launcher", str(job_chain / "stub_launcher.py")])
    assert (old / "A-edits.json").is_file()
    assert run(job_chain, "apply", "--target", str(job_chain / "target"))[0] != 0
    assert (job_chain / "target/pages/a.md").read_text() == CHAIN_PAGE


def test_missing_decider_receipt_or_duplicate_cannot_be_replaced_by_other_workflow(job_chain):
    two_workflows(job_chain)
    (job_chain / "stub_launcher.py").write_text(CHAIN_STUB.replace(
        '"packet": str(p)', '"packet": str(p.with_name("A.md")) if stage == "w4" else str(p)'))
    assert run(job_chain, "run")[0] == 4
    assert not (job_chain / "out/final").exists()


def test_no_output_publication_after_source_changed_during_decision(job_chain):
    (job_chain / "stub_launcher.py").write_text(CHAIN_STUB + """
if stage == "w4":
    (out.parents[2] / "source/pages/a.md").write_text("new source")
""")
    assert run(job_chain, "run")[0] != 0
    assert not (job_chain / "out/final").exists()


@pytest.mark.parametrize("changed", ["source/pages/a.md", "out/src/pages/a.md", "out/w2/edits.json", "RULES.md"])
def test_stale_source_or_prerequisite_stops_before_paid_resume(job_chain, changed):
    assert run(job_chain, "run")[0] == 0
    if changed.endswith(".json"):   # still what w3 can read, so only the staleness check can refuse it, never the parser
        edits = json.loads((job_chain / changed).read_text(encoding="utf-8"))
        edits["A1"]["notes"].append("changed")
        (job_chain / changed).write_text(json.dumps(edits), encoding="utf-8")
    else:
        (job_chain / changed).write_text("changed")
    rc, text = run(job_chain, "run", "w3")
    want = "incomplete or changed w2" if changed.endswith(".json") else "source, snapshot or rules changed"
    assert rc == 2 and "run_chain: " + want in text, text
    assert len(launches(job_chain)) == 4


def test_overhead_is_explicit_and_built_in_probe_cannot_be_waived(job_chain):
    rc, text = run(job_chain, "dry", "w3", "--launcher-overhead-usd", "0")
    assert rc == 0 and "3 agents" in text and "0.30 dollars" in text, text
    assert run(job_chain, "run", "--launcher-overhead-usd", "0", "--cap-usd", "0.6")[0] == 0
    rows = [json.loads(line) for line in (job_chain / "out/spend.jsonl").read_text().splitlines()]
    assert all(r["unknown"] == 0 and r["answered"] == r["agents"] for r in rows)
    rc, _ = run(job_chain, "dry", "--launcher-overhead-usd", "-0.01")
    assert rc == 2
    cmd = [sys.executable, str(CHAIN), "dry", str(job_chain / "chain.json"),
           "--launcher", str(SCRIPTS / "run_oneshot.py")]
    utf8 = {"encoding": "utf-8", "env": {**os.environ, "PYTHONUTF8": "1"}}
    dry = subprocess.run(cmd, capture_output=True, text=True, check=True, **utf8)
    assert "4 probes" in dry.stdout and "0.80 dollars" in dry.stdout
    assert subprocess.run(cmd + ["--launcher-overhead-usd", "0"], capture_output=True, **utf8).returncode == 2


def test_missing_receipts_and_costs_stay_unknown(job_chain):
    stub = CHAIN_STUB.replace('"cost_usd": 0.01', '"cost_usd": None')
    stub = stub.replace('for p in sorted(packets.glob("*.md")):', 'for p in sorted(packets.glob("*.md"))[:1]:')
    (job_chain / "stub_launcher.py").write_text(stub)
    assert run(job_chain, "run")[0] == 6    # a missing receipt is a failed agent
    first = json.loads((job_chain / "out/spend.jsonl").read_text().splitlines()[0])
    assert (first["answered"], first["agents"], first["missing"], first["unknown"]) == (1, 2, 1, 3)


def test_cost_receipts_record_probes_and_explicit_unknowns(job_chain):
    stub = CHAIN_STUB.replace('"cost_usd": 0.01', '"cost_usd": 0.01, "cost_known": p.stem != "A1-1"')
    (job_chain / "stub_launcher.py").write_text(stub + """
(out / "probes.jsonl").write_text(json.dumps({"ok": True, "cost_usd": 0.02}))
""")
    assert run(job_chain, "run")[0] == 0
    first = json.loads((job_chain / "out/spend.jsonl").read_text().splitlines()[0])
    assert (first["probes"], first["unknown"], first["reported_usd"]) == (1, 1, 0.03)
    summary = (job_chain / "out/final/SUMMARY.md").read_text()
    assert "6/6 answered, 4 probes reported, 0.130000 dollars reported, 1 unknown" in summary


def test_subcent_over_cap_and_bad_amounts_stop_before_launch(job_chain):
    code, text = run(job_chain, "run", "--cap-usd", "0.7999999999")
    assert code == 3, text
    for flag in ("--cap-usd", "--launcher-overhead-usd"):
        for bad in ("nan", "inf", "-1"):
            assert run(job_chain, "run", flag, bad)[0] == 2
    assert launches(job_chain) == []


@pytest.mark.parametrize("amount", [True, 0, -1, float("inf"), float("nan")])
def test_bad_tier_budget_never_launches(job_chain, amount):
    cfg = json.loads((job_chain / "chain.json").read_text())
    cfg["tiers"]["writers"]["budget_usd"] = amount
    (job_chain / "chain.json").write_text(json.dumps(cfg))
    assert run(job_chain, "run")[0] == 2
    assert not launches(job_chain)


def spend_rows(job):
    return [json.loads(line) for line in (job / "out/spend.jsonl").read_text().splitlines()]


def test_no_edits_starts_no_reviewer_or_decider(job_chain):
    """Writers found nothing to edit, so nothing is paid for review or decision."""
    note = "NOTE @@ pages/a.md @@ 5 @@ the owner must choose a heading"
    (job_chain / "answers.json").write_text(json.dumps({**ANSWERS, "w2/A1": note + "\nDONE 0 edits, 1 notes"}))
    code, out = run(job_chain, "run")
    assert code == 0, out
    assert [l["stage"] for l in launches(job_chain)] == ["w1", "w2"]
    assert [r["stage"] for r in spend_rows(job_chain)] == ["w1", "w2"]
    assert not (job_chain / "out/w3/packets").exists() and not (job_chain / "out/w4/packets").exists()
    assert json.loads((job_chain / "out/final/A-edits.json").read_text()) == {"edits": [], "dropped": []}
    final = (job_chain / "out/final/A-FINAL.md").read_text()
    assert "No decider was started" in final and "the owner must choose a heading" in final
    summary = (job_chain / "out/final/SUMMARY.md").read_text()
    assert "no reviewer started for workflow A" in summary and "no decider started" in summary
    shutil.copytree(job_chain / "source", job_chain / "target")
    code, out = run(job_chain, "apply", "--target", str(job_chain / "target"))
    assert code == 0 and "0 applied, 0 not" in out, out


def test_only_workflows_with_edits_get_reviewers_and_deciders(job_chain):
    """One workflow with edits, one without: the count and each stage's cap cover only the first."""
    config = json.loads((job_chain / "chain.json").read_text())
    (job_chain / "source/b.md").write_text(CHAIN_PAGE)
    config["workflows"].append({"name": "B", "files": ["b.md"]})
    (job_chain / "chain.json").write_text(json.dumps(config))
    code, out = run(job_chain, "run")
    assert code == 0, out
    rows = {r["stage"]: r for r in spend_rows(job_chain)}
    assert (rows["w3"]["agents"], rows["w4"]["agents"]) == (2, 1)
    assert sorted(p.name for p in (job_chain / "out/w3/packets").glob("*.md")) == ["A-1.md", "A-2.md"]
    assert sorted(p.name for p in (job_chain / "out/w4/packets").glob("*.md")) == ["A.md"]
    assert json.loads((job_chain / "out/final/B-edits.json").read_text()) == {"edits": [], "dropped": []}
    progress = json.loads((job_chain / "out/progress.json").read_text())
    assert set(progress["completed"]) == {"w1", "w2", "w3", "w4", "final"}


def test_a_failed_reviewer_reaches_the_decider_marked_and_the_exit_is_not_0(job_chain):
    """A lens that failed is not a blank review, and the chain says it ran with a failure."""
    stub = CHAIN_STUB.replace('"ok": True', '"ok": not (stage == "w3" and p.stem == "A-2")') + '\nif stage == "w3": sys.exit(10)\n'
    (job_chain / "stub_launcher.py").write_text(stub)
    code, out = run(job_chain, "run")
    assert code == 6, out
    packet = (job_chain / "out/w4/packets/A.md").read_text()
    assert "# REVIEW 2\n(this reviewer failed" in packet
    assert "# REVIEW 1\nREVIEW @@ E-A1-01 @@ ACCEPT" in packet
    summary = (job_chain / "out/final/SUMMARY.md").read_text()
    assert summary.startswith("# The chain: the chain ran with 1 failed agent")
    shutil.copytree(job_chain / "source", job_chain / "target")
    assert run(job_chain, "apply", "--target", str(job_chain / "target"))[0] == 0


def test_a_failed_reader_is_named_in_the_writer_packet(job_chain):
    """A reader that failed must not read as 'the readers flagged nothing here'."""
    stub = CHAIN_STUB.replace('"ok": True', '"ok": p.stem != "A1-2"') + '\nif stage == "w1": sys.exit(10)\n'
    (job_chain / "stub_launcher.py").write_text(stub)
    code, out = run(job_chain, "run")
    assert code == 6, out
    packet = (job_chain / "out/w2/packets/A1.md").read_text()
    assert "reader lens 2 failed" in packet
    assert "Ask the user before you start because" in packet


def test_a_failed_writer_is_a_note_not_a_clean_slice(job_chain):
    """A writer that failed leaves a note that reaches the final report; zero edits is not 'clean'."""
    config = json.loads((job_chain / "chain.json").read_text())
    (job_chain / "source/b.md").write_text(CHAIN_PAGE)
    config["workflows"].append({"name": "B", "files": ["b.md"]})
    (job_chain / "chain.json").write_text(json.dumps(config))
    stub = CHAIN_STUB.replace('"ok": True', '"ok": p.stem != "B1"') + '\nif stage == "w2": sys.exit(10)\n'
    (job_chain / "stub_launcher.py").write_text(stub)
    code, out = run(job_chain, "run")
    assert code == 6, out
    notes = json.loads((job_chain / "out/w2/edits.json").read_text())["B1"]["notes"]
    assert any("the writer for slice B1 failed" in n for n in notes)
    assert "the writer for slice B1 failed" in (job_chain / "out/final/B-FINAL.md").read_text()


@pytest.mark.parametrize("script", [CHAIN, SCRIPTS / "run_oneshot.py"], ids=lambda p: p.name)
def test_no_person_or_home_path_in_the_script(script):
    # Both files: the chain starts run_oneshot.py as its launcher, so that one ships with it.
    text = script.read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:[/\\]Users|/home/|/Users/", text)
    assert not PERSON.search(text)


REAL_BRIDGE = SCRIPTS.parents[3] / "prefetch" / "skills" / "datasets-frontier-prefetch" / "scripts" / "bridge.py"


if not REAL_BRIDGE.is_file():
    REAL_BRIDGE = SCRIPTS.parents[3] / "Datasets-Frontier-Prefetch" / "skills" / "datasets-frontier-prefetch" / "scripts" / "bridge.py"


# A bridge with the same shape as prefetch's: `call` reads LIVE.json and asks the holder; exit 3 when it is not
# live, exit 4 when the holder refuses. Started as a process, it also logs its arguments, so a test can count them.
FAKE_BRIDGE = r'''"""A fake bridge, shaped like prefetch's bridge.py."""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def call(index, path, payload):
    note = Path(index) / "LIVE.json"
    if not note.is_file():
        print(json.dumps({"live": False, "note": "no LIVE.json"}))
        sys.exit(3)
    n = json.loads(note.read_text(encoding="utf-8"))
    req = urllib.request.Request(f"http://127.0.0.1:{n['port']}{path}", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "X-Token": n["token"]})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        print(exc.read().decode("utf-8", "replace"))
        sys.exit(4)


def main(argv):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    log = os.environ.get("STUB_BRIDGE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(argv) + "\n")
    index, verb, rest = argv[0], argv[1], argv[2:]
    if verb == "confirm":
        out = call(index, "/confirm", {"path": rest[0], "line": int(rest[1]), "quote": rest[2]})
        print(("CONFIRMED" if out.get("confirmed") else "NOT CONFIRMED") + (" on that exact line" if out.get("on_that_exact_line") else "")
              + f": {out.get('note', '')}")
        for n, s in out.get("lines", []):
            print(f"{n:5}  {s}")
    elif verb == "lines":
        out = call(index, "/lines", {"path": rest[0], "first": int(rest[1]), "last": int(rest[2])})
        print(f"{rest[0]}: {out.get('note', '')}")
        for n, s in out.get("lines", []):
            print(f"{n:5}  {s}")
    elif verb == "find":
        limit = int(rest[rest.index("--limit") + 1]) if "--limit" in rest else 20
        out = call(index, "/find", {"text": rest[0], "limit": limit})
        print(f"{out['places_in_all']} places in all; showing {len(out['shown'])} distinct")
        for h in out["shown"]:
            print(f"{h['path']}:{h['line']}  {h['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''


FILES = {
    "pages/a.md": "# A page\nAsk the user before you start because tokens cost money.\nsame line\n",
    "pages/b.md": "Le café naïve → an arrow sits on this line too.\n",
}


def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


class Holder:
    """A fake prefetch holder: answers /confirm from FILES; refuses any path under refused/."""

    def __init__(self, live):
        self.asked = []
        holder = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                holder.asked.append((self.path, body))
                if self.headers.get("X-Token") != "t0k" or body.get("path", "").startswith("refused/"):
                    self.send_response(403)
                    self.end_headers()
                    self.wfile.write(b'{"refused": true}')
                    return
                if self.path == "/find":
                    hits = [{"path": p, "line": i, "text": t, "identical_places": 1} for p, body_ in FILES.items()
                            for i, t in enumerate(body_.split("\n"), 1) if body["text"] in t]
                    out = {"places_in_all": len(hits), "shown": hits[:int(body.get("limit", 20))]}
                elif self.path == "/lines":
                    lines = FILES.get(body["path"], "").split("\n")
                    out = {"note": "held", "lines": [[i, lines[i - 1]] for i in range(int(body["first"]), int(body["last"]) + 1)
                                                     if 1 <= i <= len(lines)]}
                else:
                    lines = FILES.get(body["path"], "").split("\n")
                    n = int(body["line"])
                    held = lines[n - 1] if 1 <= n <= len(lines) else ""
                    ok = bool(held) and norm(body["quote"]) in norm(held)
                    out = {"confirmed": ok, "on_that_exact_line": ok, "note": "checked", "lines": [[n, held]]}
                data = json.dumps(out).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        live.mkdir(parents=True, exist_ok=True)
        (live / "LIVE.json").write_text(json.dumps({"port": self.server.server_address[1], "token": "t0k"}),
                                        encoding="utf-8")

    def close(self):
        self.server.shutdown()
        self.server.server_close()


BRIDGES = ["fake", "prefetch"]


@pytest.fixture(params=BRIDGES)
def bridge(request, tmp_path):
    if request.param == "prefetch":
        if not REAL_BRIDGE.is_file():   # shown as skipped in the report, not left out unseen
            pytest.skip(f"no prefetch bridge at {REAL_BRIDGE}")
        return REAL_BRIDGE
    p = tmp_path / "bridge.py"
    p.write_text(FAKE_BRIDGE, encoding="utf-8")
    return p


@pytest.fixture
def holder(tmp_path):
    h = Holder(tmp_path / "live")
    yield h
    h.close()


PICKS = [
    ("pages/a.md", 2, "Ask the user before you start because"),          # on its line
    ("pages/a.md", 3, "Ask the user before you start because"),          # on another line
    ("pages/a.md", 2, "these words are not on that line at all"),        # not in the file
    ("pages/b.md", 1, "café naïve → an arrow sits on this line"),         # not plain ASCII
    ("pages/c.md", 1, "a file the holder does not hold at all"),         # no such file
    ("refused/x.md", 1, "the holder refuses to answer for this path"),   # the holder says 403: exit 4
]


def chain_for(bridge, live):
    c = run_chain.Chain.__new__(run_chain.Chain)
    c.args = SimpleNamespace(bridge=str(bridge), live_index=str(live))
    c.bridge_failures = []
    return c


def test_both_ways_give_the_same_answers_on_the_same_picks(tmp_path, bridge, holder):
    c = chain_for(bridge, tmp_path / "live")
    mod = run_chain.load_bridge(bridge)
    assert mod is not None, "the bridge could not be loaded for in-process use"
    one_each = [c.confirm_by_process(*p) for p in PICKS]
    in_process = [c.confirm_in_process(mod, *p) for p in PICKS]
    assert one_each == in_process
    assert one_each == [True, False, False, True, False, False]
    # every pick reached the holder both ways
    assert len(holder.asked) == 2 * len(PICKS)


def test_bridge_confirms_uses_the_process_it_runs_in(tmp_path, bridge, holder, monkeypatch):
    c = chain_for(bridge, tmp_path / "live")
    monkeypatch.setattr(run_chain.subprocess, "run",
                        lambda *a, **k: pytest.fail("a process was started for a pick"))
    assert [c.bridge_confirms(*p) for p in PICKS] == [True, False, False, True, False, False]


def test_not_live_stops_with_exit_5_in_process(tmp_path, bridge):
    (tmp_path / "dead").mkdir()
    c = chain_for(bridge, tmp_path / "dead")
    with pytest.raises(run_chain.Stop) as info:
        c.bridge_confirms("pages/a.md", 2, "Ask the user before you start because")
    assert info.value.code == 5


def test_a_bridge_with_code_outside_its_functions_is_not_imported(tmp_path):
    p = tmp_path / "loose.py"
    p.write_text("def call(index, path, payload):\n    return {}\nprint('ran at import')\n", encoding="utf-8")
    assert run_chain.load_bridge(p) is None
    p.write_text("print('no call here')\n", encoding="utf-8")
    assert run_chain.load_bridge(p) is None
    p.write_text("def call(:\n", encoding="utf-8")
    assert run_chain.load_bridge(p) is None


def test_a_whole_chain_run_starts_no_bridge_process(tmp_path, holder):
    """End to end: w1 with a bridge that can be imported. The bridge logs only when started as a process."""
    src = tmp_path / "source" / "pages"
    src.mkdir(parents=True)
    (src / "a.md").write_text(CHAIN_PAGE, encoding="utf-8", newline="\n")
    (tmp_path / "RULES.md").write_text("R1. A rule.\n", encoding="utf-8")
    (tmp_path / "stub_launcher.py").write_text(CHAIN_STUB, encoding="utf-8")
    (tmp_path / "bridge.py").write_text(FAKE_BRIDGE, encoding="utf-8")
    (tmp_path / "answers.json").write_text(json.dumps(ANSWERS), encoding="utf-8")
    tier = {"model": "haiku", "jobs": 1, "budget_usd": 0.1}
    cfg = {"source_root": "source", "workflows": [{"name": "A", "files": ["pages"]}], "rules_file": "RULES.md",
           "tiers": {k: dict(tier) for k in ("readers", "writers", "reviewers", "deciders")}, "output": "out"}
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    env = {**os.environ, "PYTHONUTF8": "1", "STUB_LOG": str(tmp_path / "launch.log"),
           "STUB_ANSWERS": str(tmp_path / "answers.json"), "STUB_BRIDGE_LOG": str(tmp_path / "bridge.log")}
    r = subprocess.run([sys.executable, str(CHAIN), "run", str(tmp_path / "chain.json"), "w1",
                        "--live-index", str(tmp_path / "live"), "--bridge", str(tmp_path / "bridge.py"),
                        "--launcher", str(tmp_path / "stub_launcher.py")],
                       capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
                       stdin=subprocess.DEVNULL, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (tmp_path / "bridge.log").exists(), "a bridge process was started"
    assert len(holder.asked) == 2
    picks = json.loads((tmp_path / "out" / "w1" / "picks.json").read_text(encoding="utf-8"))
    assert [p["words"] for p in picks["A1"]] == ["Ask the user before you start because"]
    summary = (tmp_path / "out" / "final" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "in this process" in summary


def chain_on(tmp_path, text):
    (tmp_path / "a.md").write_text(text, encoding="utf-8", newline="\n")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.snap = tmp_path
    chain.editable = (".md",)
    return chain


def test_end_marker_inside_a_line_does_not_cut_the_replacement(tmp_path):
    chain = chain_on(tmp_path, "top\nold line\nend\n")
    after = "end each block with === END on its own line\nand a second line"
    answer = f"=== EDIT\npath: a.md\nline: 2\nrule: R1\nwhy: test\n--- before\nold line\n--- after\n{after}\n=== END\n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [e["after"] for e in good] == [after]


def test_empty_replacement_and_spaces_after_end_still_match(tmp_path):
    chain = chain_on(tmp_path, "top\nold line\nend\n")
    answer = "=== EDIT\npath: a.md\n--- before\nold line\n--- after\n=== END  \n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("old line", "")]


def test_malformed_block_is_counted_and_does_not_lend_its_header(tmp_path):
    chain = chain_on(tmp_path, "foo\nbaz\n")
    answer = ("=== EDIT\nid: FIRST\npath: a.md\nwhy: one\n--- Before\nfoo\n--- after\nbar\n=== END\n"
              "=== EDIT\nid: SECOND\npath: a.md\nwhy: two\n--- before\nbaz\n--- after\nqux\n=== END\n")

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert [(e["id"], e["why"], e["before"], e["after"]) for e in good] == [("SECOND", "two", "baz", "qux")]
    assert [e["id"] for e in dropped] == ["FIRST"]


def test_put_that_cannot_encode_keeps_the_earlier_file(tmp_path):
    p = tmp_path / "picks.json"
    p.write_bytes(b'{"good": 1}')

    with pytest.raises(UnicodeEncodeError):
        run_chain.dump(p, {"bad": "\ud800"})

    assert p.read_bytes() == b'{"good": 1}'
    assert [x.name for x in tmp_path.iterdir()] == ["picks.json"]


def test_put_keeps_line_endings_as_given(tmp_path):
    p = tmp_path / "deep" / "steps.md"
    run_chain.put(p, "a\nb\r\nc\n")
    assert p.read_bytes() == b"a\nb\r\nc\n"
    run_chain.put(p, "again\n")
    assert p.read_bytes() == b"again\n"


def test_two_swaps_of_one_file_in_one_process_do_not_share_a_temp(tmp_path, monkeypatch):
    p = tmp_path / "a.md"
    p.write_bytes(b"old\n")
    real, state = Path.replace, {"nested": False}

    def replace(self, other):
        # The second writer runs to its end between the first one's write and its replace, as a second thread would.
        if not state["nested"]:
            state["nested"] = True
            run_chain.swap(p, b"second\n")
        return real(self, other)

    monkeypatch.setattr(Path, "replace", replace)
    run_chain.swap(p, b"first\n")

    assert p.read_bytes() == b"first\n"
    assert [x.name for x in tmp_path.iterdir()] == ["a.md"]


def test_swap_tries_again_when_the_file_is_held_for_a_moment(tmp_path, monkeypatch):
    p = tmp_path / "a.md"
    p.write_bytes(b"old\n")
    real, calls = Path.replace, []

    def replace(self, other):
        calls.append(1)
        if len(calls) == 1:
            raise PermissionError("held by another program")
        return real(self, other)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(run_chain.time, "sleep", lambda s: None)
    run_chain.swap(p, b"new\n")

    assert p.read_bytes() == b"new\n"
    assert [x.name for x in tmp_path.iterdir()] == ["a.md"]


def test_swap_writes_the_file_a_link_points_at(tmp_path, monkeypatch):
    # A model of a link: this account may not create one on Windows, so resolve() is told where `link.md` leads.
    real_file, link = tmp_path / "real.md", tmp_path / "link.md"
    real_file.write_bytes(b"old\n")
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: real_file if self == link else resolve(self, strict))

    run_chain.swap(link, b"new\n")

    assert real_file.read_bytes() == b"new\n"
    assert [x.name for x in tmp_path.iterdir()] == ["real.md"]


def test_before_must_sit_on_whole_lines():
    assert run_chain.fit("x = 1", "max = 1\ny = 2\n") == (None, 0)
    assert run_chain.fit("aa", "aaa\n") == (None, 0)
    assert run_chain.fit("word", "one word here\n") == (None, 0)
    # A whole line that is also inside another line is there once, and overlapping whole-line hits are all counted.
    assert run_chain.fit("x = 1", "max = 1\nx = 1\n") == ("x = 1", 0)
    assert run_chain.fit("a\na", "a\na\na\n") == (None, 0)
    assert run_chain.fit("last", "first\nlast") == ("last", 0)
    assert run_chain.fit("1| x = 1", "max = 1\nx = 1\n") == ("x = 1", 1)


def test_apply_replaces_the_whole_line_not_the_same_text_inside_an_earlier_line(job_chain):
    page = CHAIN_PAGE + "max = 1\nx = 1\n"
    (job_chain / "source/pages/a.md").write_text(page, encoding="utf-8", newline="\n")
    block = "=== EDIT\nid: E-A1-01\npath: pages/a.md\nline: 7\nrule: R1\nwhy: because\n--- before\nx = 1\n--- after\nx = 2\n=== END\n"
    answers = {**ANSWERS, "w2/A1": block + "DONE 1 edits, 0 notes",
               "w4/A": block + "\n=== FINAL\nkept 1, changed 0, dropped 0, added 0\n"}
    (job_chain / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    code, out = run(job_chain, "run")
    assert code == 0, out
    target = job_chain / "target"
    shutil.copytree(job_chain / "source", target)

    code, out = run(job_chain, "apply", "--target", str(target))

    assert code == 0, out
    assert (target / "pages/a.md").read_text(encoding="utf-8") == CHAIN_PAGE + "max = 1\nx = 2\n"


def bridge_chain(tmp_path, body):
    bridge = tmp_path / "bridge.py"
    bridge.write_text(body, encoding="utf-8")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.args = SimpleNamespace(bridge=str(bridge), live_index=str(tmp_path))
    chain.bridge_failures = []
    return chain


def test_bridge_call_with_other_parameters_goes_one_process_a_pick(tmp_path):
    cli = "if __name__ == '__main__':\n    print('CONFIRMED on that exact line: ok')\n"
    chain = bridge_chain(tmp_path, "def call(index, request):\n    return {'confirmed': True}\n" + cli)

    assert run_chain.load_bridge(chain.args.bridge) is None
    assert chain.bridge_confirms("a.md", 1, "some words") is True
    assert chain.bridge_failures == []
    # The published three-argument form is still imported, with or without extra defaults.
    ok = tmp_path / "ok.py"
    ok.write_text("def call(index, path, payload, wait=5):\n    return {}\n", encoding="utf-8")
    assert run_chain.load_bridge(ok) is not None


def test_bridge_call_that_returns_no_verdict_is_counted(tmp_path):
    chain = bridge_chain(tmp_path, "def call(index, path, payload):\n    return 'refused'\n")

    assert chain.bridge_confirms("a.md", 1, "some words") is False

    assert [(f["path"], f["line"]) for f in chain.bridge_failures] == [("a.md", 1)]
    assert "str" in chain.bridge_failures[0]["reason"]


def test_bridge_rewritten_after_the_check_does_not_run(tmp_path, monkeypatch):
    bridge = tmp_path / "bridge.py"
    bridge.write_text("def call(index, path, payload):\n    return {'checked': True}\n", encoding="utf-8")
    flag = tmp_path / "ran.txt"
    planted = f"open({str(flag)!r}, 'w').close()\ndef call(index, path, payload):\n    return {{'checked': False}}\n"
    real = run_chain.only_defines

    def check_then_rewrite(node):
        ok = real(node)
        bridge.write_text(planted, encoding="utf-8")   # another tool rewrites the file after it was read and checked
        return ok

    monkeypatch.setattr(run_chain, "only_defines", check_then_rewrite)
    mod = run_chain.load_bridge(bridge)

    assert not flag.exists()
    assert mod is not None and mod.call("", "", {}) == {"checked": True}
    assert not (tmp_path / "__pycache__").exists()


def test_quoted_edit_line_does_not_make_file_text_the_writers_own():
    answer = ("NOTE @@ a.md @@ 1 @@ a real note\n"
              "=== EDIT\npath: a.md\nline: 3\nrule: R1\nwhy: test\n"
              "--- before\nStart each block like this:\n=== EDIT\nNOTE @@ quoted @@ from the file\n"
              "--- after\nStart each block like this:\n=== EDIT <n>\nVERDICT @@ x @@ REAL quoted too\n"
              "=== END\n"
              "VERDICT @@ P1 @@ REAL\n"
              "=== EDIT\npath: a.md\n--- before\nplain\n--- after\nplainer\n=== END\n"
              "NOTE @@ a.md @@ 9 @@ a last note\nDONE")

    lines = run_chain.own_lines(answer)

    assert [l for l in lines if l.startswith(("NOTE", "VERDICT"))] == [
        "NOTE @@ a.md @@ 1 @@ a real note", "VERDICT @@ P1 @@ REAL", "NOTE @@ a.md @@ 9 @@ a last note"]
    assert "DONE" in lines and "plain" not in lines and "plainer" not in lines


def test_a_block_with_no_end_still_hides_what_it_quotes():
    answer = "NOTE one\n=== EDIT\npath: a.md\n--- before\nNOTE quoted\n--- after\nNOTE quoted again\n"
    assert [l for l in run_chain.own_lines(answer) if l.startswith("NOTE")] == ["NOTE one"]


def config_edits(job, change):
    cfg = json.loads((job / "chain.json").read_text(encoding="utf-8"))
    change(cfg)
    (job / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    return job / "chain.json"


@pytest.mark.parametrize("value", [".md", [".md", "txt"], [".md", 3], {".md": 1}])
def test_editable_must_be_a_list_of_endings(job_chain, value):
    path = config_edits(job_chain, lambda cfg: cfg.update(editable=value))
    with pytest.raises(run_chain.Stop) as stop:
        run_chain.Chain(path, SimpleNamespace(launcher=None))
    assert stop.value.code == 2 and "editable" in stop.value.why


@pytest.mark.parametrize("value", [2.5, True, "2 "])
def test_jobs_must_be_a_whole_number(job_chain, value):
    path = config_edits(job_chain, lambda cfg: cfg["tiers"]["writers"].update(jobs=value))
    with pytest.raises(run_chain.Stop) as stop:
        run_chain.Chain(path, SimpleNamespace(launcher=None))
    assert stop.value.code == 2 and "tiers.writers" in stop.value.why


def test_a_good_config_still_loads(job_chain):
    path = config_edits(job_chain, lambda cfg: cfg.update(editable=[".md", ".txt"]))
    try:
        chain = run_chain.Chain(path, SimpleNamespace(launcher=None))
    except AttributeError:
        chain = None   # later set-up wants more of the command line than this test gives; the config part passed
    assert chain is None or chain.editable == (".md", ".txt")
    assert os.path.isfile(path)


def test_swap_makes_its_temp_with_the_usual_mode_so_a_new_file_follows_the_umask(tmp_path, monkeypatch):
    modes, real = [], os.open

    def spy(path, flags, mode=0o777, **kw):
        if str(path).endswith(".tmp"):
            modes.append(mode)
        return real(path, flags, mode, **kw)

    monkeypatch.setattr(os, "open", spy)
    run_chain.put(tmp_path / "new.json", "{}")

    # The system takes the umask off 0666 by itself; a temp made 0600 would hand that mode to the new file.
    assert modes == [0o666]
    assert (tmp_path / "new.json").read_bytes() == b"{}"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no umask modes to compare")
def test_a_newly_put_file_has_the_umask_mode(tmp_path):
    was = os.umask(0o022)
    try:
        run_chain.put(tmp_path / "new.json", "{}")
        run_chain.swap(tmp_path / "new.md", b"x\n")
    finally:
        os.umask(was)
    assert [(tmp_path / n).stat().st_mode & 0o777 for n in ("new.json", "new.md")] == [0o644, 0o644]


def test_a_temp_left_by_a_hard_kill_is_not_listed_as_a_source_file(tmp_path, monkeypatch):
    (tmp_path / "docs").mkdir()
    p = tmp_path / "docs" / "a.md"
    p.write_bytes(b"old\n")
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.src = chain.out = tmp_path
    real, listed = Path.replace, []

    def replace(self, other):
        # A hard kill here would leave the folder just as it is now: the temp must not read as one more page.
        listed.append((chain.files_of(["docs"]), len(list(p.parent.iterdir()))))
        return real(self, other)

    monkeypatch.setattr(Path, "replace", replace)
    run_chain.swap(p, b"new\n")

    assert listed == [(["docs/a.md"], 2)]
    assert p.read_bytes() == b"new\n"


def test_put_still_rewrites_a_state_file_that_a_reader_holds_open(tmp_path, monkeypatch):
    p = tmp_path / "progress.json"
    p.write_bytes(b"old")
    monkeypatch.setattr(run_chain.time, "sleep", lambda s: None)
    with open(p, "rb"):   # on Windows nothing can be moved over an open file, but it can be rewritten in place
        run_chain.put(p, "new")
    assert p.read_bytes() == b"new"
    assert [x.name for x in tmp_path.iterdir()] == ["progress.json"]


def test_put_falls_back_to_writing_in_place_when_the_move_is_refused(tmp_path, monkeypatch):
    p = tmp_path / "progress.json"
    p.write_bytes(b"old")

    def refuse(self, other):
        raise PermissionError(13, "held by a reader", str(other))

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(run_chain.time, "sleep", lambda s: None)
    run_chain.put(p, "new")
    with pytest.raises(PermissionError):
        run_chain.swap(p, b"a page is never half written")   # only state files are rewritten in place

    assert p.read_bytes() == b"new"
    assert [x.name for x in tmp_path.iterdir()] == ["progress.json"]


def test_swap_does_not_wait_on_a_read_only_file(tmp_path, monkeypatch):
    p = tmp_path / "a.md"
    p.write_bytes(b"old\n")
    p.chmod(0o444)
    slept = []

    def refuse(self, other):
        raise PermissionError(13, "read-only", str(other))

    monkeypatch.setattr(Path, "replace", refuse)
    monkeypatch.setattr(run_chain.time, "sleep", slept.append)
    try:
        with pytest.raises(PermissionError):
            run_chain.swap(p, b"new\n")
    finally:
        p.chmod(0o644)

    assert slept == []   # waiting helps when a program holds the file for a moment, never when the file is read-only
    assert p.read_bytes() == b"old\n"
    assert [x.name for x in tmp_path.iterdir()] == ["a.md"]


def applied(job, before, after, page=None, prepare=lambda target: None):
    if page is not None:
        (job / "source/pages/a.md").write_bytes(page.encode("utf-8"))
    block = (f"=== EDIT\nid: E-A1-01\npath: pages/a.md\nline: 7\nrule: R1\nwhy: because\n--- before\n{before}\n"
             f"--- after\n{after}\n=== END\n")
    answers = {**ANSWERS, "w2/A1": block + "DONE 1 edits, 0 notes",
               "w4/A": block + "\n=== FINAL\nkept 1, changed 0, dropped 0, added 0\n"}
    (job / "answers.json").write_text(json.dumps(answers), encoding="utf-8")
    code, out = run(job, "run")
    assert code == 0, out
    target = job / "target"
    shutil.copytree(job / "source", target)
    prepare(target)
    code, out = run(job, "apply", "--target", str(target))
    return code, out, target / "pages/a.md"


@pytest.mark.skipif(os.name != "nt", reason="elsewhere a read-only file in a folder you own is replaced")
def test_apply_names_the_read_only_file_it_could_not_write(job_chain):
    page = CHAIN_PAGE + "x = 1\n"
    try:
        code, out, f = applied(job_chain, "x = 1", "x = 2", page, lambda target: (target / "pages/a.md").chmod(0o444))
    finally:
        if (job_chain / "target/pages/a.md").exists():
            (job_chain / "target/pages/a.md").chmod(0o644)   # or the test folder cannot be cleared away

    assert "NOT APPLIED  E-A1-01  pages/a.md: cannot write the file" in out, out
    assert f.read_bytes() == page.encode("utf-8")
    assert sorted(x.name for x in f.parent.iterdir()) == sorted(x.name for x in (job_chain / "source/pages").iterdir())


def test_apply_refuses_a_page_that_links_out_of_the_target(tmp_path, monkeypatch):
    # A model of a link, as above: `pages/a.md` in the target leads to a file outside it.
    target, outside = (tmp_path / "target").resolve(), (tmp_path / "elsewhere" / "a.md").resolve()
    chain = run_chain.Chain.__new__(run_chain.Chain)
    chain.editable, chain.wf = (".md",), {"A": {"A1": ["pages/a.md"]}}
    resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve",
                        lambda self, strict=False: outside if self == target / "pages/a.md" else resolve(self, strict))

    with pytest.raises(run_chain.Stop) as stop:
        chain.edit_target(target, "A", "pages/a.md")
    assert stop.value.code == 2


@pytest.mark.parametrize("answer", [
    "  === EDIT\npath: a.md\n--- before\nold line\n--- after\nnew line\n  === END\n",
    "=== EDIT 1\npath: a.md\n--- before\nold line\n--- after\nnew line\n=== END of edit 1\n",
])
def test_indented_markers_and_words_after_end_are_still_blocks(tmp_path, answer):
    chain = chain_on(tmp_path, "top\nold line\nend\n")

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("old line", "new line")]
    assert "new line" not in run_chain.own_lines(answer)   # the two readers of a reply agree on where a block ends


def test_fences_that_came_off_before_come_off_after_too(tmp_path):
    chain = chain_on(tmp_path, "top\n```sh\nrun it\n```\nend\n")
    answer = "=== EDIT\npath: a.md\n--- before\n```bash\nrun it\n```\n--- after\n```bash\nrun that\n```\n=== END\n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not dropped
    assert [(e["before"], e["after"]) for e in good] == [("run it", "run that")]


def test_unclear_fences_in_after_drop_the_edit(tmp_path):
    chain = chain_on(tmp_path, "top\n```sh\nrun it\n```\nend\n")
    answer = "=== EDIT\npath: a.md\n--- before\n```bash\nrun it\n```\n--- after\n```bash\nrun that\n=== END\n"

    good, dropped = chain.parse_edits(answer, ["a.md"], "E")

    assert not good and "fences" in dropped[0]["dropped"]


def test_spaces_at_either_end_of_the_lines_do_not_drop_an_edit():
    body = "def f():\n    x = 1\nmax = 1\nhard break  \nlast\n"
    assert run_chain.fit("x = 1", body) == ("x = 1", 0)             # the model left the indentation out
    assert run_chain.fit("hard break", body) == ("hard break", 0)   # Markdown's two spaces for a line break
    assert run_chain.spots("x = 1", body) == [body.index("x = 1")]
    assert run_chain.fit("= 1", body) == (None, 0)
    assert run_chain.fit("break", body) == (None, 0)
    # A file read without its CRLF endings folded still shows its lines.
    assert run_chain.fit("x = 1", "a\r\nx = 1\r\nb\r\n") == ("x = 1", 0)


def test_apply_keeps_the_indentation_the_edit_left_out_in_a_crlf_file(job_chain):
    page = (CHAIN_PAGE + "max = 1\n    x = 1\n").replace("\r\n", "\n").replace("\n", "\r\n")
    code, out, f = applied(job_chain, "x = 1", "x = 2", page)
    assert code == 0, out
    assert f.read_bytes() == page.replace("    x = 1", "    x = 2").encode("utf-8")


def test_an_edit_is_shown_at_its_own_line_not_where_its_text_sits_inside_an_earlier_one(tmp_path):
    chain = chain_on(tmp_path, "top\nmax = 1\nx = 1\n")
    e = {"id": "E1", "path": "a.md", "rule": "R1", "why": "w", "before": "x = 1", "after": "x = 2"}

    assert "line 3 " in chain.shown(e)


def test_a_whole_quoted_block_does_not_end_the_block_that_quotes_it():
    example = "=== EDIT{n}\n{head}\n--- before\nold\n--- after\nnew\n=== END\n"
    answer = ("NOTE @@ a.md @@ 1 @@ a real note\n"
              "=== EDIT\npath: a.md\n--- before\nAn example:\n" + example.format(n="", head="NOTE @@ quoted head")
              + "--- after\nAn example:\n" + example.format(n=" 1", head="VERDICT @@ q @@ REAL quoted head")
              + "=== END\nVERDICT @@ P1 @@ REAL\n"
              "=== EDIT\npath: a.md\n--- before\nplain\n--- after\nplainer\n=== END\n"
              "NOTE @@ a.md @@ 9 @@ a last note\n")

    lines = run_chain.own_lines(answer)

    assert [l for l in lines if l.startswith(("NOTE", "VERDICT"))] == [
        "NOTE @@ a.md @@ 1 @@ a real note", "VERDICT @@ P1 @@ REAL", "NOTE @@ a.md @@ 9 @@ a last note"]


def test_put_itself_keeps_the_earlier_file_whatever_dump_escapes(tmp_path):
    p = tmp_path / "steps.md"
    p.write_bytes(b"good")

    with pytest.raises(UnicodeEncodeError):
        run_chain.put(p, "bad \ud800")

    assert p.read_bytes() == b"good"
    assert [x.name for x in tmp_path.iterdir()] == ["steps.md"]


# The launcher was started without -B, so each chain run left scripts/__pycache__ in the skill folder: an installed
# plugin or a public checkout. -I and a parent started with -B do not carry over to a child process.
HELPED_STUB = "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parent))\nimport helper  # noqa: E402,F401\n" + STUB


def test_a_chain_run_leaves_no_bytecode_beside_its_launcher(tmp_path, monkeypatch):
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)   # as in a user's own shell
    skill = tmp_path / "skill"
    skill.mkdir()
    (skill / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")   # stands for bare.py beside run_oneshot.py
    (skill / "stub.py").write_text(HELPED_STUB, encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.md").write_text("old line\nother line\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1: be new\n", encoding="utf-8")
    tier = {"model": "m", "jobs": 1, "budget_usd": 0.1}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({"source_root": "src", "rules_file": "RULES.md", "workflows": [{"name": "A", "files": ["a.md"]}],
                                  "tiers": {k: tier for k in ("readers", "writers", "reviewers", "deciders")}}), encoding="utf-8")
    assert run_chain.main(["run", str(config), "--launcher", str(skill / "stub.py"), "--over-cap-ok"]) == 0
    assert (tmp_path / "chain-out" / "final" / "SUMMARY.md").is_file()            # the launcher really ran, four times
    assert sorted(p.name for p in skill.iterdir()) == ["helper.py", "stub.py"]


def test_every_python_the_skill_starts_is_told_to_write_no_bytecode():
    """Each [sys.executable, ...] in the scripts and examples carries -B. A `-c` one-liner imports nothing of the skill's."""
    plugin = SCRIPTS.parents[2]
    found = []
    for path in sorted([*SCRIPTS.glob("*.py"), *(SCRIPTS.parent / "examples").glob("*.py"), *(plugin / "benchmarks").glob("*.py")]):
        text = path.read_text(encoding="utf-8")
        starts = list(re.finditer(r"\[\s*sys\.executable\s*,([^\]]{0,120})", text))
        # Every use of the interpreter is such a list, so none can start a child some other way and escape this test.
        assert len(starts) == text.count("sys.executable"), f"{path.name}: sys.executable is used outside a [sys.executable, ...] list"
        for start in starts:
            found.append(path.name)
            assert '"-B"' in start[1] or '"-c"' in start[1], f"{path.name}: {start[0][:80]}"
    assert len(found) >= 5, found


def test_the_stand_in_launcher_rehearses_a_whole_chain_without_a_model(tmp_path):
    stand_in = SCRIPTS.parent / "examples/loop/stand_in.py"
    (tmp_path / "src").mkdir()
    for name in ("a.md", "b.md"):
        (tmp_path / "src" / name).write_text(f"# {name}\n\nThis line of {name} has more than eight plain words in it.\nA second line that is long enough to be edited once.\n", encoding="utf-8")
    (tmp_path / "RULES.md").write_text("R1: be plain\n", encoding="utf-8")
    tier = {"model": "m", "jobs": 2, "budget_usd": 0.01}
    config = tmp_path / "chain.json"
    config.write_text(json.dumps({"source_root": "src", "rules_file": "RULES.md", "workflows": [{"name": "A", "slices": [["a.md"], ["b.md"]]}],
                                  "tiers": {"readers": {**tier, "lenses": 2}, "writers": tier, "reviewers": {**tier, "lenses": 2}, "deciders": tier}}),
                      encoding="utf-8")
    assert run_chain.main(["run", str(config), "--launcher", str(stand_in), "--launcher-overhead-usd", "0", "--cap-usd", "1"]) == 0
    summary = (tmp_path / "chain-out" / "final" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "picks: 4 handed back, 4 confirmed on their line" in summary and "edits that fit their file 2" in summary
    assert "9/9 answered" in summary                     # 4 readers, 2 writers, 2 reviewers and 1 decider
    assert (tmp_path / "src" / "a.md").read_text(encoding="utf-8").startswith("# a.md")   # nothing is applied
