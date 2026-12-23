"""Offline tests for run_chain.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_run_chain.py
"""
import json
import subprocess
import sys
import types
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_chain  # noqa: E402


def test_f025_wrapping_fences_come_off_after(tmp_path):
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


def test_f026_bridge_code_does_not_run_at_import(tmp_path, monkeypatch):
    ran = []

    def hit():
        ran.append(1)
        return lambda f: f

    probe = types.ModuleType("f026_probe")
    probe.hit = hit
    monkeypatch.setitem(sys.modules, "f026_probe", probe)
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
        path.write_text("from f026_probe import hit\n" + body, encoding="utf-8")
        if run_chain.load_bridge(path) is not None or ran:
            wrong.append(name)
    assert wrong == []

    # An imported module that exits must mean the fallback, not the end of the chain.
    (tmp_path / "f026_exits.py").write_text("raise SystemExit(7)\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    exits = tmp_path / "exits.py"
    exits.write_text("import f026_exits\n" + call, encoding="utf-8")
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


def test_f027_resolve_exact_wins_and_wrong_directory_is_refused():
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


def test_f028_glob_skips_hidden_files(tmp_path):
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


def test_f029_undecodable_input_is_refused_before_archiving(tmp_path, capsys):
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


def test_f030_second_run_on_same_output_is_refused(tmp_path, monkeypatch):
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


def test_f032_line_range_uses_first_number(tmp_path, monkeypatch):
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


BRIDGE = '''
import sys


def call(index, route, body):
    if body["line"] == 1:
        raise ConnectionResetError("the holder dropped the connection")
    return {"confirmed": True}


if __name__ == "__main__":
    out = call(sys.argv[1], "/confirm", {"path": sys.argv[3], "line": int(sys.argv[4]), "quote": sys.argv[5]})
    print("CONFIRMED" if out["confirmed"] else "NOT CONFIRMED")
'''


def test_f033_bridge_exception_is_not_confirmed(tmp_path):
    bridge = tmp_path / "bridge.py"
    bridge.write_text(BRIDGE, encoding="utf-8")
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


def test_f035_unterminated_block_does_not_swallow_the_next(tmp_path):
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


def test_f036_fences_and_blank_lines_in_after(monkeypatch):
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

    # The plain wrapper cases are test_f025's. Here: a wrapper round a code block that belongs to the replacement.
    block = "Run this:\n```bash\nls\n```"
    assert parse("```\nold line\n```", f"```\n{block}\n```") == ("old line", block)

    # A bare blank line between numbered lines is kept, in the replacement and in `before`.
    assert parse("2| old line", "2| first\n\n4| second") == ("old line", "first\n\nsecond")
    assert parse("2| old line\n\n4| last line", "2| new line") == ("old line\n\nlast line", "new line")


def test_f025_f036_nested_wrapper_and_unclear_fences(monkeypatch):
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


def test_f041_resume_keeps_exit_6_for_reused_failures(tmp_path):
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


def test_f044_runs_without_docstring(tmp_path, monkeypatch, capsys):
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
