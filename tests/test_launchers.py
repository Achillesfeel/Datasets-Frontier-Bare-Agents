"""Rules the launchers share: receipts, environments, limits, timeouts and stopping. Offline."""
import argparse
import builtins
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

import bare
import run_chain
import run_oneshot
import run_oneshot as reader
import run_oneshot as ro
import run_tool_worker
import run_tool_worker as tw
import run_tool_worker as worker
import synthesis_check as sc
import test_calibrate
import test_run_chain
import workflow
from test_calibrate import cal

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


# argv[1] is the mode; the rest is the real claude command line. The prompt comes on stdin, and
# "Reply OK" marks the load check. The report of a worker is what it found in its --settings file.
CHILD = r"""
import json, pathlib, sys, time
mode, args = sys.argv[1], sys.argv[2:]
here = pathlib.Path.cwd()
discovery = "stream-json" in args and "Reply OK" in args
if mode == "mark" and discovery:
    (here / "discovered").touch()
prompt = "" if discovery else sys.stdin.read()
probe = prompt == "Reply OK"
if discovery:
    skills = sorted(p.name for p in (here / ".claude" / "skills").iterdir()) + ["dataviz"]
    print(json.dumps({"type": "system", "subtype": "init", "skills": skills}))
    sys.exit(0)
if mode == "limit":
    sys.exit("You've hit your usage limit; it resets at 5pm")
if mode == "broken":
    sys.exit("boom")
if mode == "slow" and not probe:
    time.sleep(6)
usage = {"input_tokens": 6000}
if mode == "cached":
    usage = {"input_tokens": 4, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 40000}
report = "no settings"
if "--settings" in args:
    report = pathlib.Path(args[args.index("--settings") + 1]).read_text(encoding="utf-8")
failed = mode == "error" and not probe and here.name == "w1"
print(json.dumps({"is_error": failed, "subtype": "error_during_execution" if failed else "success",
                  "result": report, "usage": usage, "num_turns": 1, "total_cost_usd": 0.01}))
"""


def run_doer(monkeypatch, capsys, tmp_path, mode, *extra, folders=1, guards=None):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = {"hooks": {"PreToolUse": guards}} if guards else {}
    (home / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("HOME", str(home))          # Path.home() on POSIX
    monkeypatch.setenv("USERPROFILE", str(home))   # Path.home() on Windows
    real = tw.worker_cmd
    monkeypatch.setattr(tw, "worker_cmd", lambda *a, **k: [sys.executable, "-c", CHILD, mode, *real(*a, **k)[1:]])
    monkeypatch.setattr(tw.shutil, "which", lambda name: "/usr/bin/claude")
    (tmp_path / "t.md").write_text("Work in {DIR}", encoding="utf-8")
    dirs = [tmp_path / f"w{i}" for i in range(folders)]
    for d in dirs:
        d.mkdir(exist_ok=True)
    out = tmp_path / "out.jsonl"
    monkeypatch.setattr(sys, "argv", ["run_tool_worker.py", "--prompt-file", str(tmp_path / "t.md"), "--dirs",
                                      *map(str, dirs), "--model", "sonnet", "--tools", "Read", "--budget-usd", "1",
                                      "--jobs", "1", "--out", str(out), *extra])
    code = tw.main()
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    return code, rows, capsys.readouterr().err


def test_load_check_counts_cached_tokens(monkeypatch, capsys, tmp_path):
    # Claude Code reports most of a heavy start load as cache tokens: 4 + 3,000 + 40,000 = 43,004.
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "cached")
    assert code == 12 and rows == [] and "43004" in err, err


def test_probe_failure_that_is_not_a_limit_exits_12(monkeypatch, capsys, tmp_path):
    # Exit 11 tells the caller to wait and rerun; a broken probe is a failed load check, exit 12.
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "broken")
    assert code == 12 and rows == [] and "boom" in err, err


def test_oneshot_load_limit_is_the_documented_3000(monkeypatch, capsys, tmp_path):
    (tmp_path / "p.md").write_text("packet", encoding="utf-8")
    (tmp_path / "steps.md").write_text("Read it.", encoding="utf-8")
    started = []
    monkeypatch.setattr(ro.shutil, "which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(ro, "probe", lambda *a, **k: {"input_tokens": 3001})
    monkeypatch.setattr(ro, "run_one", lambda *a, **k: started.append(a) or {"ok": True})
    code = ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "p.md"), "--model", "haiku",
                    "--budget-usd", "0.1"])
    assert code == 12 and started == [], capsys.readouterr().err
    monkeypatch.setattr(ro, "probe", lambda *a, **k: {"input_tokens": 3000})
    monkeypatch.setattr(ro, "run_one", lambda *a, **k: started.append(a) or
                        {"ok": True, "seconds": 0, "input_tokens": 3000, "output_tokens": 1, "cost_usd": 0})
    code = ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "p.md"), "--model", "haiku",
                    "--budget-usd", "0.1"])
    assert code == 0 and len(started) == 1, capsys.readouterr().err


def test_guard_hooks_reach_the_started_agent(monkeypatch, capsys, tmp_path):
    guards = [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "plain", guards=guards)
    assert code == 0, err
    assert [r["report"] for r in rows] == [json.dumps({"hooks": {"PreToolUse": guards}})]


def test_one_failed_agent_makes_the_run_exit_10(monkeypatch, capsys, tmp_path):
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "error", folders=2)
    assert [r["ok"] for r in rows] == [True, False], err
    assert code == 10, err


def test_stuck_agent_is_stopped_at_the_timeout(monkeypatch, capsys, tmp_path):
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "slow", "--timeout", "1")
    assert [r["error"] for r in rows] == ["timed out after 1s"], err
    assert code == 10, err


def test_skill_option_switches_every_other_skill_off(monkeypatch, capsys, tmp_path):
    given = tmp_path / "given"
    given.mkdir()
    (given / "SKILL.md").write_text("given", encoding="utf-8")
    other = tmp_path / "w0" / ".claude" / "skills" / "other"
    other.mkdir(parents=True)
    code, _, err = run_doer(monkeypatch, capsys, tmp_path, "plain", "--skill", str(given))
    assert code == 0, err
    assert (tmp_path / "w0" / ".claude" / "skills" / "given" / "SKILL.md").is_file()
    data = json.loads((tmp_path / "w0" / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert data["skillOverrides"] == {"dataviz": "off", "other": "off"}


def _skilled_wave(monkeypatch, capsys, root, count, prepare=None):
    """Set up a --skill wave. Returns the folders discovery started claude in, and each folder's overrides."""
    given = root / "given"
    given.mkdir(parents=True)
    (given / "SKILL.md").write_text("given", encoding="utf-8")
    folders = [root / f"w{i}" for i in range(count)]
    for folder in folders:
        folder.mkdir()
        if prepare:
            prepare(folder)
    with monkeypatch.context() as m:
        m.setattr(tw, "run_one", lambda *a: {"ok": True, "cost_usd": 0, "turns": 1})
        code, _, err = run_doer(m, capsys, root, "mark", "--skill", str(given), "--jobs", "4",
                                "--confirm-count", str(count), folders=count)
    assert code == 0, err
    started = [f.name for f in folders if (f / "discovered").exists()]
    overrides = [json.loads((f / ".claude" / "settings.json").read_text(encoding="utf-8"))["skillOverrides"]
                 for f in folders]
    return started, overrides


def test_equal_folders_share_one_discovery_start(monkeypatch, capsys, tmp_path):
    # Every folder got its skills from the launcher, yet each one cost a full CLI start before the probe.
    def differ(folder):   # an own skill in each folder: every one still needs its own list
        (folder / ".claude" / "skills" / f"own-{folder.name}").mkdir(parents=True)

    started, overrides = _skilled_wave(monkeypatch, capsys, tmp_path / "equal", 24)
    assert started == ["w0"]
    assert overrides == [{"dataviz": "off"}] * 24
    # Counted, not timed: a clock comparison of two waves of real processes went red on a loaded PC.
    started, overrides = _skilled_wave(monkeypatch, capsys, tmp_path / "differ", 24, differ)
    assert len(started) == 24
    assert overrides == [{f"own-w{i}": "off", "dataviz": "off"} for i in range(24)]


def batch(tmp_path, monkeypatch, probe=None):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    (tmp_path / "steps.md").write_text("do it", encoding="utf-8")
    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "load_check", probe or (lambda *a: 12))
    return ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "a.md"), "--model", "haiku", "--budget-usd", "0.1"])


def test_a_second_batch_into_the_same_folder_is_refused_before_it_spends(tmp_path, monkeypatch, capsys):
    seen = []

    def probe(*_):                                             # the first batch is at its paid load check
        seen.append(batch(tmp_path, monkeypatch, lambda *a: pytest.fail("the second batch spent")))
        return 12
    assert batch(tmp_path, monkeypatch, probe) == 12
    assert seen == [5]
    assert "another run is using" in capsys.readouterr().err


def test_the_folder_is_free_again_afterwards(tmp_path, monkeypatch):
    assert batch(tmp_path, monkeypatch) == batch(tmp_path, monkeypatch) == 12


def test_a_killed_batch_leaves_nothing_that_blocks_the_next(tmp_path, monkeypatch):
    code = f"import sys,os; sys.path.insert(0,{str(Path(ro.__file__).parent)!r}); import bare\nwith bare.only_run({str(tmp_path / 'answers')!r}) as mine:\n assert mine; os._exit(9)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 9
    assert batch(tmp_path, monkeypatch) == 12


def test_the_lock_is_never_sent_as_a_packet(tmp_path):
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    with bare.only_run(tmp_path / "answers"):
        pass
    assert [p.name for p in ro.packet_list(None, str(tmp_path), "**/*")] == ["a.md"]


def reply(quote):
    return {"status": "clear", "input": 1, "expected": 2, "observed": 2, "file": "a.py", "line": 1, "quote": quote, "reason": "traced"}


@pytest.mark.parametrize("quote", ["e", " ", ")", "return", "tot"])
def test_a_scrap_of_a_line_is_not_a_citation(quote):
    with pytest.raises(ValueError, match="citation|incomplete"):
        workflow.evidence(reply(quote), {"a.py": b"    return total(e)\n"})


@pytest.mark.parametrize("line, quote", [("    return total(e)", "return total(e)"), ("    return total(e)", "total(e)"), ("  }", "}"), ("ok", "ok")])
def test_a_whole_line_or_a_real_part_of_one_is_a_citation(line, quote):
    assert workflow.evidence(reply(quote), {"a.py": (line + "\n").encode()}) is True


def rows(path):
    return [{"id": 1, "path": "README.md", "line": 3, "says": "5"}], [{"claim": "It is 5", "row": 1, "path": path, "line": 3, "says": "5"}]


def test_names_that_differ_only_by_case_are_pointed_out():
    found = sc.check(*rows("readme.md"))
    assert len(found) == 1 and found[0].startswith("CASE DIFFERS")


def test_a_windows_path_has_no_case():
    finder, claim = rows("C:/Work/README.md")
    finder[0]["path"] = "c:/work/readme.md"
    assert sc.check(finder, claim) == []


def test_another_way_to_write_the_same_path_is_still_the_same():
    assert sc.check(*rows(".\\README.md")) == []


NAMES = test_run_chain.NAMES


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError("disk full")])
def test_a_stage_cut_short_is_reported_as_unknown_cost_not_as_nothing_spent(tmp_path, monkeypatch, capsys, error):
    chain, _, _ = test_run_chain.make(tmp_path, monkeypatch, done=False)

    def oneshot(stage="w1", n=3):
        chain.flight = dict(stage="w1", agents=3, ceiling_usd="0.35", unknown=4)   # as oneshot sets it before the launch
        raise error
    monkeypatch.setattr(chain, "begin", lambda start: None)
    monkeypatch.setattr(chain, "w1", oneshot)
    with pytest.raises(type(error)):
        chain.run_stages("w1", ["w1"])
    text = (chain.out / "STOPPED.md").read_text(encoding="utf-8")
    assert "0/3 answered" in text and "4 unknown" in text and "at most 0.35 dollars" in text


def test_oneshot_marks_the_stage_it_launches_as_running_until_its_receipts_are_counted(tmp_path, monkeypatch):
    source = Path(run_chain.__file__).read_text(encoding="utf-8")      # structural: the two ends of the mark
    assert source.index('self.flight = self.progress["in_flight"]') < source.index("rc = subprocess.run(cmd") \
        < source.index("self.spend.append(receipt)") < source.index("self.flight = None\n        self.progress.pop")


def test_a_report_that_is_missing_after_the_last_marker_stops_the_chain(tmp_path, monkeypatch):
    chain, _, _ = test_run_chain.make(tmp_path, monkeypatch, done=False)
    test_run_chain.at_w4(chain, monkeypatch, dropped=[{**test_run_chain.EDIT, "dropped": "x"}])
    reply = ("=== EDIT\nid: F1\npath: a.md\nline: 2\nrule: R1\nwhy: w\n--- before\nstep one\n--- after\n"
             "step 1\n=== FINAL\n=== END\n=== FINAL\n")
    monkeypatch.setattr(chain, "answer", lambda stage, stem: reply)
    with pytest.raises(run_chain.Stop) as stop:
        chain.w4()
    assert stop.value.code == 4


def test_a_blank_line_at_the_end_of_both_parts_adds_none_to_the_file(tmp_path, monkeypatch):
    chain, _, _ = test_run_chain.make(tmp_path, monkeypatch, done=False)
    block = "=== EDIT\nid: F1\npath: a.md\nline: 2\nrule: R\nwhy: w\n--- before\nstep one\n\n--- after\nstep 1\n\n=== END\n"
    good, dropped = chain.parse_edits(block, NAMES, "T")
    assert dropped == [] and (good[0]["before"], good[0]["after"]) == ("step one", "step 1")


def test_edits_are_listed_when_their_report_cannot_be_written(tmp_path, monkeypatch, capsys):
    chain, _, target = test_run_chain.make(tmp_path, monkeypatch)
    (chain.out / "final" / "APPLY.md").write_bytes(b"\xff\xfe not utf-8 \xff")
    monkeypatch.setattr(chain, "checked", lambda stages: {"attempt": "1"})
    assert chain.apply(target) == 0
    out = capsys.readouterr().out
    assert "applied      F1  a.md" in out and "report:" not in out


def test_no_packet_is_paid_for_when_the_output_folder_cannot_be_written(tmp_path, monkeypatch):
    (tmp_path / "probes.jsonl").mkdir()
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"cost_usd": 0.01, "input_tokens": 5})
    said = []
    assert ro.load_check(["claude"], {}, SimpleNamespace(timeout=30), tmp_path, said.append) == 2
    assert any("no packet was sent" in line for line in said)


def test_a_crlf_packet_that_fits_once_read_is_not_refused_by_its_size_on_disk(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 1000)
    packet = tmp_path / "p.md"
    packet.write_bytes(b"x\r\n" * 340)                                 # 1,020 bytes on disk, 680 once read
    args = SimpleNamespace(contract=False, model="haiku")
    assert ro.show_plan(args, "do", [packet], 0.1, 1) == 0
    assert json.loads(capsys.readouterr().out)["too_large"] == []


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to move a file another program holds")
def test_an_answer_whose_file_is_held_for_a_moment_is_kept(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("body", encoding="utf-8")
    said = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "the answer", "stop_reason": "end_turn"})
    monkeypatch.setattr(bare, "run_tree", lambda *a, **k: subprocess.CompletedProcess(a, 0, said, ""))
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) == 1:
            raise PermissionError(13, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(ro.os, "replace", replace)
    row = ro.run_one(["claude"], {}, "do", packet, tmp_path / "p.answer.md", 30)
    assert row["ok"] and (tmp_path / "p.answer.md").read_text(encoding="utf-8") == "the answer"


def test_the_earlier_answer_stays_when_this_run_could_not_write_its_own(tmp_path, monkeypatch):
    (tmp_path / "result.json").write_text('{"result": "earlier"}', encoding="utf-8")
    said = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "new"})

    def run_tree(*args, **kwargs):
        (tmp_path / "result.json").mkdir()                             # the worker leaves a folder under that name
        return subprocess.CompletedProcess(args, 0, said, "")
    monkeypatch.setattr(tw, "run_tree", run_tree)
    row = tw.run_one(["claude"], tmp_path, "do", 30)
    assert "could not write" in json.dumps(row)
    assert json.loads((tmp_path / "prev-result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_a_govcloud_model_id_is_accepted():
    assert bare.check_model("us-gov.anthropic.claude-sonnet-4-5-20250929-v1:0")


def test_a_run_whose_reader_has_gone_keeps_its_exit_code():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import workflow\n"
            "class Runner:\n"
            "    def finish(self, code): print('{}'); return code\n"
            "sys.stdin.read(); sys.exit(workflow.report(Runner(), 3))\n")
    with subprocess.Popen([sys.executable, "-B", "-c", code, str(SCRIPTS)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        process.stdout.close()                                         # the reader has gone before anything is printed
        process.stdin.close()
        errors = process.stderr.read().decode("utf-8", "replace")
        assert process.wait(60) == 3, errors
    assert "report not finished" in errors and "Traceback" not in errors


NON_ASCII = "Łódź Đ café ✓"   # Ł is C5 81 and Đ is C4 90 in UTF-8; 0x81 and 0x90 are undefined in cp1252


# Child stand-in for claude: echoes the prompt (last argv item, or stdin with --stdin) and its env names,
# writing UTF-8 bytes as claude does.
ECHO_CHILD = r"""
import json, os, sys
use_stdin = "--stdin" in sys.argv
prompt = sys.stdin.buffer.read().decode("utf-8") if use_stdin else sys.argv[-1]
inner = json.dumps({"echo": prompt, "env": sorted(k.upper() for k in os.environ), "text": %r}, ensure_ascii=False)
if "stream-json" in sys.argv:
    ev = {"type": "system", "subtype": "init", "skills": [inner]}
    sys.stdout.buffer.write((json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8"))
else:
    out = {"result": inner, "is_error": False, "subtype": "success", "usage": {"input_tokens": 7}}
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
""" % NON_ASCII


FAKE_CMD = [sys.executable, "-c", ECHO_CHILD, "--output-format", "json", "--max-turns", "5"]
STDIN_CMD = FAKE_CMD + ["--stdin"]   # the launchers send every prompt on stdin


ENV_FIXTURE = {
    "GH_TOKEN": "secret-gh", "GITHUB_TOKEN": "secret-gh2", "AWS_SECRET_ACCESS_KEY": "secret-aws",
    "ANTHROPIC_API_KEY": "fake-key", "CLAUDE_CONFIG_DIR": "fake-dir", "CLAUDECODE": "1", "MY_EXTRA": "x",
}


# What a session sets for itself. None of it is an agent's, and --pass-env does not change that.
SESSION_OWN = ("CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_SESSION_ID",
               "CLAUDE_CODE_SESSION_ACCESS_TOKEN", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_PID")


CLAUDE_OTHER = ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH", "CLAUDE_EFFORT", "CLAUDE_SOMETHING_NEW")


CLAUDE_NEEDED = ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
                 "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_GIT_BASH_PATH")


ENV_FIXTURE.update({n: "fake" for n in SESSION_OWN + CLAUDE_OTHER + CLAUDE_NEEDED})


# Windows facts about the machine. Without them a tool in the worker expands %SystemDrive% or %ProgramData% to the
# literal text and writes there: a folder named "%SystemDrive%" was found in a worker's folder on 2 Dec 2026.
# Set here on every OS (the real value where there is one), so Linux CI sees the allow-list lose one too.
MACHINE_FACTS = ("SYSTEMDRIVE", "PROGRAMDATA", "PROGRAMFILES", "WINDIR")


ENV_FIXTURE.update({n: os.environ.get(n, "fake") for n in MACHINE_FACTS})


PROBE_REPLY = mock.Mock(stdout='{"usage": {"input_tokens": 7}}', stderr="", returncode=0)


class Base(unittest.TestCase):
    def setUp(self):
        # In a Windows venv, python.exe is a launcher that starts the real Python as its child. Killing the
        # launcher (listed_skills does) can leave that child holding this folder for a moment, and the clean-up
        # then fails with WinError 32. The folder is in TEMP either way.
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        p = mock.patch.dict(os.environ, ENV_FIXTURE)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def check_env(self, names, extra_passed=False):
        names = set(names)
        for leaked in ("GH_TOKEN", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "CLAUDECODE", *SESSION_OWN, *CLAUDE_OTHER):
            self.assertNotIn(leaked, names, f"{leaked} reached the worker")
        for kept in ("PATH", "ANTHROPIC_API_KEY", *CLAUDE_NEEDED):
            self.assertIn(kept, names)
        for machine_fact in MACHINE_FACTS:
            self.assertIn(machine_fact, names, f"{machine_fact} did not reach the worker")
        if os.name == "nt":
            self.assertIn("SYSTEMROOT", names)
        self.assertEqual("MY_EXTRA" in names, extra_passed)


class ToolWorkerEncoding(Base):
    def test_run_one_decodes_utf8_output(self):
        row = tw.run_one(STDIN_CMD, self.dir, "do {NAME} " + NON_ASCII, 60)
        inner = json.loads(row["report"])
        self.assertEqual(inner["text"], NON_ASCII)
        self.assertEqual(inner["echo"], f"do {self.dir.name} {NON_ASCII}")
        self.assertIn(NON_ASCII, (self.dir / "result.json").read_text(encoding="utf-8"))

    def test_probe_decodes_utf8_output(self):
        self.assertEqual(tw.probe(STDIN_CMD, self.dir, 60), {"input_tokens": 7, "cost_usd": None})


class ToolWorkerEnv(Base):
    def test_run_one_env_allow_list(self):
        self.check_env(json.loads(tw.run_one(STDIN_CMD, self.dir, "x", 60)["report"])["env"])

    def test_listed_skills_env_allow_list(self):
        self.check_env(json.loads(tw.listed_skills(FAKE_CMD, self.dir, 60)[0])["env"])

    def test_pass_env_adds_a_name_but_never_the_sessions_own(self):   # one start checks both: the name is in, theirs are out
        with mock.patch.object(tw, "PASS_ENV", ["MY_EXTRA", "CLAUDECODE", *SESSION_OWN]):
            self.check_env(json.loads(tw.run_one(STDIN_CMD, self.dir, "x", 60)["report"])["env"], extra_passed=True)

    def test_probe_env_allow_list(self):
        with mock.patch.object(tw.bare, "run_tree", return_value=PROBE_REPLY) as run:
            tw.probe(STDIN_CMD, self.dir, 60)
        self.check_env(n.upper() for n in run.call_args.kwargs["env"])

    def test_cli_pass_env_option(self):
        with mock.patch.object(tw, "PASS_ENV", []), mock.patch.object(sys, "argv", [
                "run_tool_worker.py", "--prompt-file", "p", "--dirs", "d", "--model", "bad model!", "--tools", "Read",
                "--budget-usd", "1", "--jobs", "1", "--pass-env", "MY_EXTRA", "--pass-env", "OTHER"]), \
                mock.patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                tw.main()
            self.assertEqual(tw.PASS_ENV, ["MY_EXTRA", "OTHER"])


# A one-shot stand-in: reads the prompt on stdin and streams it back with its env names, as claude streams an answer.
ONESHOT_CHILD = r"""
import json, os, sys
prompt = sys.stdin.buffer.read().decode("utf-8")
inner = json.dumps({"echo": prompt, "env": sorted(k.upper() for k in os.environ), "text": %r}, ensure_ascii=False)
for ev in ({"type": "assistant", "message": {"content": [{"type": "text", "text": inner}]}},
           {"type": "result", "is_error": False, "subtype": "success", "usage": {"input_tokens": 7}}):
    sys.stdout.buffer.write((json.dumps(ev, ensure_ascii=False) + "\n").encode("utf-8"))
""" % NON_ASCII


class OneshotEncodingAndEnv(Base):
    def run_packet(self, pass_env=()):
        packet = self.dir / "p.md"
        packet.write_text("note " + NON_ASCII, encoding="utf-8")
        cmd = [sys.executable, "-c", ONESHOT_CHILD]
        row = ro.run_one(cmd, bare.worker_env(list(pass_env)), "task " + NON_ASCII, packet, self.dir / "a.md", 60)
        self.assertTrue(row["ok"], row)
        return json.loads((self.dir / "a.md").read_text(encoding="utf-8"))

    def test_run_one_sends_and_reads_utf8(self):
        got = self.run_packet()
        self.assertEqual(got["text"], NON_ASCII)
        # Text-mode stdin turns each newline into CRLF on Windows, as it always has for every launcher.
        self.assertEqual(got["echo"].replace("\r\n", "\n"), f"task {NON_ASCII}\n\nnote {NON_ASCII}")

    def test_probe_decodes_utf8(self):
        cmd = [sys.executable, "-c", ONESHOT_CHILD]
        self.assertEqual(ro.probe(cmd, bare.worker_env(), 60), {"input_tokens": 7, "cost_usd": None})

    def test_env_allow_list(self):
        self.check_env(self.run_packet()["env"])

    def test_pass_env_adds_a_name_but_never_the_sessions_own(self):
        self.check_env(self.run_packet(["MY_EXTRA", "CLAUDECODE", *SESSION_OWN])["env"], extra_passed=True)

    def test_cli_pass_env_option(self):
        seen = {}
        (self.dir / "s.md").write_text("s", encoding="utf-8")
        (self.dir / "p.md").write_text("p", encoding="utf-8")
        with mock.patch.object(ro, "probe", lambda cmd, env, timeout: seen.setdefault("env", env) and {"error": "stop"}), \
                mock.patch.object(ro.shutil, "which", lambda name: "/usr/bin/claude"), \
                mock.patch("sys.stderr"):
            ro.main(["--prompt-file", str(self.dir / "s.md"), "--packet", str(self.dir / "p.md"), "--model", "haiku",
                     "--budget-usd", "1", "--pass-env", "MY_EXTRA"])
        self.check_env(seen["env"], extra_passed=True)


class ListedSkillsStream(Base):
    def test_a_line_that_is_not_an_object_is_skipped(self):
        child = 'import json; print("[1]"); print(json.dumps({"type": "system", "subtype": "init", "skills": ["a"]}))'
        cmd = [sys.executable, "-c", child, "--output-format", "json", "--max-turns", "5"]
        self.assertEqual(tw.listed_skills(cmd, self.dir, 60), ["a"])


class DoerPromptOnStdin(Base):
    """A doer's prompt went on the command line: over about 32K characters Windows refused it, and a prompt
    starting with "- " could be read as an option."""

    def test_long_prompt(self):
        prompt = "x" * 40_000
        self.assertEqual(json.loads(tw.run_one(STDIN_CMD, self.dir, prompt, 60)["report"])["echo"], prompt)

    def test_prompt_starting_with_a_dash_is_not_in_argv(self):   # the stand-in parses no options: argv is where a dash could be misread
        with mock.patch.object(tw.bare, "WorkerTree", wraps=tw.WorkerTree) as tree:
            tw.run_one(STDIN_CMD, self.dir, "- secret task", 60)
        self.assertNotIn("- secret task", tree.call_args.args[0])


LIMIT_TEXT = "You've hit your usage limit"


# argv[1] is the file that counts starts. "json" mode prints the CLI's error reply on stdout;
# "stderr" mode prints the limit on stderr only and exits 1, with nothing on stdout.
LIMIT_CHILD = r"""
import json, sys
with open(sys.argv[1], "a", encoding="utf-8") as f:
    f.write("started\n")
if sys.argv[2] == "stderr":
    sys.stderr.write(%r)
    sys.exit(1)
print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": %r,
                  "usage": {"input_tokens": 1500}}))
""" % (LIMIT_TEXT, LIMIT_TEXT)


def child(counter: Path, mode: str) -> list[str]:
    # --max-turns and --output-format are here because run_tool_worker.py rewrites them for its probe.
    return [sys.executable, "-c", LIMIT_CHILD, str(counter), mode, "--max-turns", "5", "--output-format", "json"]


def starts(counter: Path) -> int:
    return counter.read_text(encoding="utf-8").count("started") if counter.exists() else 0


def run(mod, monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", argv)
    if hasattr(mod, "shutil"):
        monkeypatch.setattr(mod.shutil, "which", lambda name: "/usr/bin/claude")
    try:
        code = mod.main()
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr().err


def oneshot_argv(tmp_path, n):
    packets = tmp_path / "packets"
    packets.mkdir()
    for i in range(n):
        (packets / f"p{i}.md").write_text("packet", encoding="utf-8")
    (tmp_path / "steps.md").write_text("Read it.", encoding="utf-8")
    return ["run_oneshot.py", "--prompt-file", str(tmp_path / "steps.md"), "--packets-dir", str(packets),
            "--model", "haiku", "--jobs", "1", "--budget-usd", "0.1"]


def doer_argv(tmp_path, n):
    (tmp_path / "t.md").write_text("Work in {DIR}", encoding="utf-8")
    dirs = []
    for i in range(n):
        (tmp_path / f"w{i}").mkdir()
        dirs.append(str(tmp_path / f"w{i}"))
    return ["run_tool_worker.py", "--prompt-file", str(tmp_path / "t.md"), "--dirs", *dirs, "--model", "sonnet",
            "--tools", "Bash", "--budget-usd", "1", "--jobs", "1"]


def pass_oneshot_probe(monkeypatch):
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 1500})


def pass_doer_probe(monkeypatch):
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 6000, "cost_usd": 0})


# Exit 11 means "a usage limit stopped the run": rerun the unfinished part later. Both launchers document it.

def test_oneshot_limit_stops_further_starts_and_exits_11(monkeypatch, capsys, tmp_path):
    counter = tmp_path / "starts.txt"
    pass_oneshot_probe(monkeypatch)
    monkeypatch.setattr(ro, "oneshot_cmd", lambda *a, **k: child(counter, "json"))
    code, err = run(ro, monkeypatch, capsys, oneshot_argv(tmp_path, 4))
    assert starts(counter) == 1, err
    assert code == 11, err


def test_doer_limit_on_the_last_folder_exits_11(monkeypatch, capsys, tmp_path):
    counter = tmp_path / "starts.txt"
    pass_doer_probe(monkeypatch)
    monkeypatch.setattr(tw, "worker_cmd", lambda *a, **k: child(counter, "json"))
    code, err = run(tw, monkeypatch, capsys, doer_argv(tmp_path, 1))
    assert code == 11 and "stopped on a limit" in err, err


# The probe is the first worker. A limit it meets is a limit (exit 11), not a failed load check (exit 12).

def test_oneshot_probe_sees_a_limit_on_stderr(monkeypatch, capsys, tmp_path):
    counter = tmp_path / "starts.txt"
    monkeypatch.setattr(ro, "oneshot_cmd", lambda *a, **k: child(counter, "stderr"))
    code, err = run(ro, monkeypatch, capsys, oneshot_argv(tmp_path, 2))
    assert starts(counter) == 1, "only the probe should start"
    assert code == 11 and LIMIT_TEXT in err, err


def test_doer_probe_misses_a_limit_on_stderr(monkeypatch, capsys, tmp_path):
    counter = tmp_path / "starts.txt"
    monkeypatch.setattr(tw, "worker_cmd", lambda *a, **k: child(counter, "stderr"))
    code, err = run(tw, monkeypatch, capsys, doer_argv(tmp_path, 2))
    assert starts(counter) == 1, "only the probe should start"
    assert code == 11 and LIMIT_TEXT in err, err


# Bad input is exit 4 with a message; the doer crashed with a traceback instead.

def test_doer_crashes_on_a_missing_prompt_file(monkeypatch, capsys, tmp_path):
    argv = doer_argv(tmp_path, 1)
    argv[argv.index("--prompt-file") + 1] = str(tmp_path / "nope.md")
    code, err = run(tw, monkeypatch, capsys, argv)
    assert code == 4 and "nope.md" in err, err


@pytest.fixture
def never_launch(monkeypatch, tmp_path):
    def blocked(*args, **kwargs):
        pytest.fail("unexpected launch")

    monkeypatch.setattr(subprocess, "Popen", blocked)
    monkeypatch.setattr(worker, "worker_env", lambda: {})
    monkeypatch.setattr(reader.bare, "worker_env", lambda extra: {})
    monkeypatch.setattr(worker.shutil, "which", lambda name: "fixture/claude.cmd")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "login"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setattr(worker.tempfile, "tempdir", str(tmp_path))


def reader_args(tmp_path):
    return [
        "--model",
        "haiku",
        "--budget-usd",
        "1",
        "--jobs",
        "1",
        "--prompt-file",
        str(tmp_path / "prompt"),
        "--packets-dir",
        str(tmp_path),
    ]


def worker_args(tmp_path, *dirs):
    return [
        "worker",
        "--model",
        "sonnet",
        "--budget-usd",
        "1",
        "--jobs",
        "1",
        "--prompt-file",
        str(tmp_path / "prompt"),
        "--tools",
        "Read",
        "--dirs",
        *map(str, dirs),
    ]


@pytest.mark.usefixtures("never_launch")
@pytest.mark.parametrize("empty", ["", " \t\r\n", "\ufeff   "])
def test_reject_empty_inputs_before_probe(tmp_path, monkeypatch, empty):
    prompt = tmp_path / "prompt"
    prompt.write_text(empty, encoding="utf8")
    (tmp_path / "first.md").write_text("valid")
    monkeypatch.setattr(sys, "argv", worker_args(tmp_path, tmp_path))
    monkeypatch.setattr(worker, "guard_hooks", lambda: pytest.fail("late refusal"))
    with pytest.raises(SystemExit) as stopped:
        worker.main()
    assert stopped.value.code == 2
    with pytest.raises(SystemExit):
        reader.main(reader_args(tmp_path))
    prompt.write_text("read")
    (tmp_path / "second.md").write_text(empty, encoding="utf8")
    for flags in ([], ["--plan"]):
        with pytest.raises(SystemExit):
            reader.main(reader_args(tmp_path) + flags)
    assert not (tmp_path / "answers").exists()


@pytest.mark.usefixtures("never_launch")
@pytest.mark.parametrize("nested", [True, False])
def test_overlap_refused_before_skill_copy(tmp_path, monkeypatch, nested):
    child = tmp_path / "child"
    child.mkdir()
    (child / "SKILL.md").write_text("skill")
    (tmp_path / "prompt").write_text("go")
    argv = worker_args(tmp_path, tmp_path)
    argv += [str(child), "--skills", "on"] if nested else ["--skill", str(child)]
    monkeypatch.setattr(sys, "argv", argv)
    if nested:
        assert worker.main() == 5
    else:
        with pytest.raises(SystemExit) as exc:
            worker.main()
        assert exc.value.code == 2
    assert not (tmp_path / ".claude").exists()


@pytest.mark.usefixtures("never_launch")
def test_launch_settings_are_temporary_and_no_memory_is_opened(tmp_path, monkeypatch):
    child = tmp_path / "work"
    child.mkdir()
    (tmp_path / "prompt").write_text("check")
    original = [{"matcher": "Bash", "hooks": [{"type": "command", "command": "guard"}]}]
    config = tmp_path / "login"
    config.mkdir()
    settings = config / "settings.json"
    settings.write_text(json.dumps({"hooks": {"PreToolUse": original, "Stop": ["omit"]}}))
    before = settings.read_bytes()
    (tmp_path / "CLAUDE.md").write_text("parent")
    (tmp_path / "CLAUDE.local.md").write_text("parent local")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude/CLAUDE.md").write_text("parent project")
    (child / "CLAUDE.md").write_text("worker-specific")
    real = Path.open

    def watched(self, *args, **kwargs):
        if self.name in ("CLAUDE.md", "CLAUDE.local.md"):
            pytest.fail("opened memory")
        return real(self, *args, **kwargs)

    # Path.open is one way in of several: the same check for open(), io.open, os.open and shutil's copies.
    def watch(module, name):
        route = getattr(module, name)

        def guarded(*args, **kwargs):
            for file in args[:2]:   # the path, and for a copy where it goes
                if isinstance(file, (str, os.PathLike)) and os.path.basename(os.fspath(file)) in ("CLAUDE.md", "CLAUDE.local.md"):
                    pytest.fail("opened memory")
            return route(*args, **kwargs)

        monkeypatch.setattr(module, name, guarded)

    for module, name in ((builtins, "open"), (io, "open"), (os, "open"), (shutil, "copyfile")):
        watch(module, name)

    seen = []

    def inspect(args, cmd, *rest):
        assert cmd[0] == "fixture/claude.cmd"
        assert cmd[cmd.index("--setting-sources") + 1] == "project"
        path = Path(cmd[cmd.index("--settings") + 1])
        seen.append(path)
        data = json.loads(path.read_bytes())
        assert data["hooks"] == {"PreToolUse": original}
        for name in ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md"):
            assert (tmp_path / name).as_posix() in data["claudeMdExcludes"]
            assert (child / name).as_posix() not in data["claudeMdExcludes"]
        return 0

    monkeypatch.setattr(Path, "open", watched)
    monkeypatch.setattr(worker, "run_all", inspect)
    monkeypatch.setattr(sys, "argv", worker_args(tmp_path, child) + ["--skills", "on"])
    assert worker.main() == 0
    assert not seen[0].exists() and settings.read_bytes() == before
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    home = tmp_path / "home" / ".claude"
    home.mkdir(parents=True)
    (home / "settings.json").write_bytes(before)
    assert worker.guard_hooks() == original


def valid_contract():
    return {
        "status": "complete",
        "answer": "ok",
        "evidence": [{"file": "a", "claim": "duplicate", "start_line": 1, "end_line": 2}],
        "proposed_edits": [
            {"file": "a", "start_line": 2, "end_line": 2, "replacement": "", "rationale": "delete duplicate"}
        ],
        "missing_context": [{"symbol_or_range": "var", "reason": "need definition"}],
        "uncertainties": ["value at runtime"],
    }


@pytest.mark.usefixtures("never_launch")
@pytest.mark.parametrize(
    "field,key,bad",
    [
        ("evidence", "claim", " "),
        ("evidence", "file", None),
        ("evidence", "start_line", True),
        ("evidence", "start_line", 0),
        ("evidence", "end_line", 2.0),
        ("proposed_edits", "end_line", 1),
        ("proposed_edits", "file", ""),
        ("proposed_edits", "replacement", None),
        ("proposed_edits", "rationale", " "),
        ("missing_context", "symbol_or_range", ""),
        ("missing_context", "reason", []),
        ("uncertainties", None, False),
        ("uncertainties", None, " "),
        ("evidence", None, "text"),
    ],
)
def test_nested_contract_items(field, key, bad):
    reply = valid_contract()
    assert not reader.check_contract(reply, "a", [])
    if key:
        reply[field][0][key] = bad
    else:
        reply[field][0] = bad
    assert any(field + "[0]" in error for error in reader.check_contract(reply, "a", []))


def events(*rows):
    return "\n".join(map(json.dumps, rows))


RESULT = {"type": "result", "subtype": "success", "result": "done", "modelUsage": {"claude-example-1": {}}}


@pytest.mark.usefixtures("never_launch")
@pytest.mark.parametrize("reason", ["max_tokens", "max_output_tokens", "model_context_window_exceeded"])
def test_incomplete_text_kept_but_failed(tmp_path, monkeypatch, reason):
    packet = tmp_path / "p.md"
    packet.write_text("input")
    output = tmp_path / "a.md"
    message = {
        "type": "assistant",
        "message": {
            "model": "claude-example-1",
            "stop_reason": reason,
            "content": [{"type": "text", "text": "partial"}],
        },
    }
    proc = subprocess.CompletedProcess([], 0, events(message, RESULT | {"result": "partial"}), "")
    monkeypatch.setattr(reader.bare, "run_tree", lambda *a, **k: proc)
    monkeypatch.setattr(worker, "run_tree", lambda *a, **k: proc)
    rows = [reader.run_one([], {}, "task", packet, output, 3), worker.run_one([], tmp_path, "task", 3)]
    assert output.read_text() == "partial" and rows[1]["report"] == "partial"
    for row in rows:
        assert not row["ok"] and row["stop"] == reason
        assert not row["cost_known"] and row["cost_usd"] is None
        assert row["model_ids"] == ["claude-example-1"]


@pytest.mark.usefixtures("never_launch")
@pytest.mark.parametrize(
    "denied,reverse,allowed",
    [
        (["a", "b"], False, False),
        (["b"], False, False),
        (["b"], True, False),
        (["a"], True, True),
        (["a"], False, True),
        ([], False, True),
    ],
)
def test_last_invocation_controls_recovery(tmp_path, monkeypatch, denied, reverse, allowed):
    calls = [{"type": "tool_use", "id": key, "name": "Read", "input": "private argument"} for key in "ab"]
    responses = [{"type": "tool_result", "tool_use_id": key, "is_error": key in denied} for key in "ab"]
    denials = [{"tool_use_id": key, "tool_name": "Read", "tool_input": "private argument"} for key in denied]
    data = events(
        {"type": "assistant", "message": {"content": calls, "model": "claude-other-1"}},
        {"type": "user", "message": {"content": responses[::-1] if reverse else responses}},
        RESULT | {"total_cost_usd": 0, "permission_denials": denials},
    )
    monkeypatch.setattr(worker, "run_tree", lambda *a, **k: subprocess.CompletedProcess([], 0, data, ""))
    row = worker.run_one([], tmp_path, "task", 3)
    assert row["ok"] is allowed
    assert row["tool_calls"] == 2 and len(row["permission_denials"]) == len(denied)
    assert row["recovered"] is (bool(denied) and allowed)
    assert row["last_tool_refused"] is ("b" in denied)
    assert row["model_ids"] == ["claude-other-1", "claude-example-1"] and row["cost_known"]
    assert "private argument" not in json.dumps(row) + (tmp_path / "result.json").read_text()


@pytest.mark.usefixtures("never_launch")
def test_refusal_without_confirmed_recovery_fails(tmp_path, monkeypatch):
    error = {"type": "tool_result", "tool_use_id": "a", "is_error": True,
             "content": "Claude requested permissions to use Read, but you haven't granted it yet."}
    for data in (
        events(RESULT | {"permission_denials": [{"tool_name": "Read"}]}),
        events({"type": "user", "message": {"content": [error]}}, RESULT),
        events(
            {
                "type": "user",
                "message": {"content": [error, dict(error, tool_use_id="b", content="other error")]},
            },
            RESULT,
        ),
    ):
        monkeypatch.setattr(worker, "run_tree", lambda *a, **k: subprocess.CompletedProcess([], 0, data, ""))
        row = worker.run_one([], tmp_path, "task", 3)
        assert not row["ok"] and not row["recovered"]


@pytest.mark.usefixtures("never_launch")
def test_doer_probe_and_partial_cost_reporting(tmp_path, monkeypatch, capsys):
    (tmp_path / "prompt").write_text("check")
    monkeypatch.setattr(sys, "argv", worker_args(tmp_path, tmp_path))
    monkeypatch.setattr(worker, "probe", lambda *a: {"input_tokens": 10, "cost_usd": 0.07})
    monkeypatch.setattr(
        worker, "run_tree", lambda *a, **k: subprocess.CompletedProcess([], 0, events(RESULT), "")
    )
    assert worker.main() == 0
    assert "including probe $0.070000, 1 unknown" in capsys.readouterr().err


@pytest.mark.usefixtures("never_launch")
def test_reported_models_and_unknown_probe_cost(tmp_path, monkeypatch):
    (tmp_path / "prompt").write_text("check")
    (tmp_path / "one.md").write_text("input")
    answer = {
        "type": "assistant",
        "message": {"model": "claude-example-1", "content": [{"type": "text", "text": "ok"}]},
    }

    counted = dict(RESULT, usage={"input_tokens": 100})      # a load check with no token count is an error now

    def process(cmd, **kwargs):
        assert cmd[0] == "fixture/claude.cmd"
        return subprocess.CompletedProcess(cmd, 0, events(answer, counted), "")

    monkeypatch.setattr(reader.bare, "run_tree", process)
    assert reader.main(reader_args(tmp_path)) == 0
    for name in ("results", "probes"):
        meta = json.loads((tmp_path / "answers" / (name + ".jsonl")).read_bytes())
        assert meta["model_ids"] == ["claude-example-1"]
        assert meta["cost_usd"] is None and not meta["cost_known"]


@pytest.mark.usefixtures("never_launch")
def test_no_result_retains_text_without_success(tmp_path, monkeypatch):
    (tmp_path / "one.md").write_text("input")
    answer = {"type": "assistant", "message": {"content": [{"type": "text", "text": "unfinished"}]}}
    proc = subprocess.CompletedProcess([], 0, events(answer), "")
    monkeypatch.setattr(reader.bare, "run_tree", lambda *a, **k: proc)
    monkeypatch.setattr(worker, "run_tree", lambda *a, **k: proc)
    output = tmp_path / "answer.md"
    shot = reader.run_one([], {}, "task", tmp_path / "one.md", output, 3)
    doer = worker.run_one([], tmp_path, "task", 3)
    assert not shot["ok"] and not doer["ok"]
    assert output.read_text() == "unfinished" and doer["report"] == "unfinished"
    assert not json.loads((tmp_path / "result.json").read_bytes())["cost_known"]


GOOD = "def check(m):\n    import sys\n    def near(a, b):\n        return abs(a - b) < 1\n    assert near(m['a'].f(1), 2), 'x'"


def test_the_bare_function_is_accepted():
    assert workflow.one_function(GOOD)
    assert workflow.one_function(GOOD + "\n\n# a closing remark\n")


@pytest.mark.parametrize("reply", [
    GOOD + "\n\n_ = sys.exit(0)",
    GOOD + "\nimport sys",
    GOOD + "\ncheck = lambda m: None",
    GOOD + "\ndef _run(check): return 0",
    GOOD + "\ndef check(m): pass",
    GOOD + "\nclass A:\n    sys.exit(0)",
    GOOD + "\nLIMIT = 3",
    "def check(m) -> sys.exit(0):\n    pass",
    "def check(m=sys.exit(0)):\n    pass",
    "def check(m: sys.exit(0)):\n    pass",
    "def check(m, n=1):\n    pass",
    "def check(m, *rest):\n    pass",
    "def check(m):",
    "def check(m):\n    x = '\0'",
    "def check(m):\n    return " + "(" * 5000,
])
def test_anything_beside_it_is_refused(reply):
    assert workflow.one_function(reply) is False


def test_the_prompt_asks_for_exactly_that():
    assert "Put every import and helper inside it" in workflow.ONE_FUNCTION


def link(at, to):
    """A folder link this user may make: a junction on Windows, a symlink elsewhere."""
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)
    else:
        at.symlink_to(to, target_is_directory=True)


@pytest.mark.parametrize("inside", ["", "skills"])
def test_a_linked_setup_is_refused_before_anything_is_copied_or_paid(tmp_path, monkeypatch, capsys, inside):
    real = tmp_path / "project" / ".claude"
    (real / "skills" / "mine").mkdir(parents=True)
    (real / "settings.json").write_text("{}", encoding="utf-8")
    skill = tmp_path / "helper"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: helper\n---\n", encoding="utf-8")
    prompt = tmp_path / "task.md"
    prompt.write_text("do it", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    if inside:
        (work / ".claude").mkdir()
        link(work / ".claude" / inside, real / inside)
    else:
        link(work / ".claude", real)
    before = sorted(str(p) for p in real.rglob("*"))
    monkeypatch.setattr(tw, "run_all", lambda *a: pytest.fail("a worker was started"))
    monkeypatch.setattr(tw.shutil, "which", lambda name: "claude")
    argv = ["run_tool_worker.py", "--prompt-file", str(prompt), "--dirs", str(work), "--model", "sonnet", "--tools", "Read", "--budget-usd", "1", "--jobs", "1"]
    monkeypatch.setattr(sys, "argv", argv + ["--skill", str(skill)])
    assert tw.main() == 5
    said = capsys.readouterr().err
    # tmp_path is named after this test, so it holds "link": match the refusal's own words beside the path instead
    assert f"{work / '.claude' / inside} is a link" in said
    assert (sorted(str(p) for p in real.rglob("*")), (real / "settings.json").read_text(encoding="utf-8")) == (before, "{}")
    monkeypatch.setattr(tw, "run_all", lambda *a: 0)            # without --skill nothing is written there, so a link is fine
    monkeypatch.setattr(sys, "argv", argv)
    assert tw.main() == 0


@pytest.mark.parametrize("said,code,want", [
    ("checked\nWITNESS: MATCH\n", 1, 1),
    ("WITNESS: MATCH\r\n\r\n", 1, 1),
    ("Traceback (most recent call last):\n  ...\nZeroDivisionError: division by zero\n", 1, "no match line"),
    ("WITNESS: MATCH\nTraceback (most recent call last):\nOSError: disk\n", 1, "no match line"),       # it said so, then crashed
    ("", 1, "no match line"),
    ("", 0, 0),
    ("WITNESS: MATCH\n", 2, 2),
])
def test_a_witness_passes_only_when_it_says_so(tmp_path, said, code, want):
    log = tmp_path / "check.log"
    log.write_bytes(said.encode())
    assert workflow.witnessed(code, log) == want


def test_unambiguous_answer():
    assert run_oneshot.parse_answer('{"a":1}', []) == {"a": 1}
    for raw in ['{"a":1,"a":2}', '{"a":1e999}', '{"a":NaN}', '~~~\n{"a":1}']:
        assert run_oneshot.parse_answer(raw, []) is None


def test_receipt_duplicate_stops_and_reserves(tmp_path):
    run = workflow.Run(SimpleNamespace(output=tmp_path), Decimal("10"))
    folder = tmp_path / "write/1/answers"
    folder.mkdir(parents=True)
    row = json.dumps({"ok": True, "cost_usd": .13, "packet": "writer.md"})
    (folder / "results.jsonl").write_text((row + "\n") * 2)
    (folder / "probes.jsonl").write_text('{"ok":true,"cost_usd":0.01}')
    with pytest.raises(ValueError, match="receipt"):
        run.account("write", 1, ["writer"], "example", Decimal("1"), 0)
    assert run.spent == Decimal(".14")
    assert run.reserved == Decimal(".13")


def test_per_folder_discovery_and_failure(monkeypatch, tmp_path):
    dirs = [tmp_path / n for n in ("one", "two", "three")]
    monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: ["keep", d.name])
    assert run_tool_worker.discover_hidden([], dirs, ["keep"], 2) == [["one"], ["two"], ["three"]]
    with pytest.raises(ValueError, match="not found"):
        run_tool_worker.discover_hidden([], dirs, ["absent"], 2)


def _claude_folder(folder):
    skill = folder / ".claude/skills/keep"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("keep")
    (folder / ".claude/settings.json").write_text('{"skillOverrides": {"old": "off"}}')
    return folder


def _discovered(monkeypatch, dirs, twins=None):
    """The folders whose own list was read, with every folder's result checked against its own list, or against
    the list of the folder `twins` names for it."""
    seen = []
    monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: seen.append(d) or ["keep", d.name])
    hidden = run_tool_worker.discover_hidden([], dirs, ["keep"], 1)
    assert hidden == [[name] for name in twins or [d.name for d in dirs]]
    return seen


def test_equal_folders_share_a_list_and_its_failure(monkeypatch, tmp_path):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two", "three")]
    assert _discovered(monkeypatch, dirs, ["one", "one", "one"]) == dirs[:1]
    with pytest.raises(ValueError, match="not found"):   # the named skill is on disk but Claude Code does not list it
        monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: ["other"])
        run_tool_worker.discover_hidden([], dirs, ["keep"], 1)


@pytest.mark.parametrize("path, text", [
    (".claude/skills/own/SKILL.md", "own"),                      # one more skill
    (".claude/skills/keep/SKILL.md", "name: other"),             # the same skill name with other content
    (".claude/commands/own.md", "own"),                          # commands are listed with the skills
    (".claude/settings.json", '{"skillOverrides": {}}'),         # other overrides
    (".git", "gitdir: elsewhere"),                               # its own repository, so another search upwards
])
def test_a_folder_that_differs_gets_its_own_list(monkeypatch, tmp_path, path, text):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two", "three")]
    (dirs[1] / path).parent.mkdir(parents=True, exist_ok=True)
    (dirs[1] / path).write_text(text)
    assert _discovered(monkeypatch, dirs, ["one", "two", "one"]) == dirs[:2]


@pytest.mark.parametrize("path, text", [
    (".claude/settings.json", '{"enabledPlugins": {"a@b": true}}'),   # plugins can be installed for one path only
    (".claude/settings.json", "not json"),
    (".git", "gitdir: elsewhere"),
])
def test_equal_folders_with_a_path_bound_part_are_not_grouped(monkeypatch, tmp_path, path, text):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two")]
    for folder in dirs:
        (folder / path).write_text(text)
    assert _discovered(monkeypatch, dirs) == dirs


@pytest.mark.parametrize("name", ["Settings.json", "SETTINGS.LOCAL.JSON"])
def test_settings_in_another_case_are_still_settings(monkeypatch, tmp_path, name):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two")]
    for folder in dirs:
        (folder / ".claude/settings.json").unlink()
        (folder / ".claude" / name).write_text('{"enabledPlugins": {"a@b": true}}')
    if (dirs[0] / ".claude" / name.lower()).exists():   # Windows and macOS open this file as settings.json, so its plugins count
        assert _discovered(monkeypatch, dirs) == dirs
    else:   # Linux: Claude Code never opens it, so it is a file like any other and equal folders share one list
        assert _discovered(monkeypatch, dirs, ["one", "one"]) == dirs[:1]


def test_equal_folders_under_other_parents_are_not_grouped(monkeypatch, tmp_path):
    dirs = [_claude_folder(tmp_path / n) for n in ("a/one", "b/one")]
    assert _discovered(monkeypatch, dirs) == dirs


def test_a_linked_skill_is_not_grouped(monkeypatch, tmp_path):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two")]
    (tmp_path / "far").mkdir()
    for folder in dirs:
        link = folder / ".claude/skills/far"
        if os.name == "nt":   # a junction needs no privilege, and Python does not call it a symlink
            import _winapi
            _winapi.CreateJunction(str(tmp_path / "far"), str(link))
        else:
            link.symlink_to(tmp_path / "far", target_is_directory=True)
    assert _discovered(monkeypatch, dirs) == dirs


LIVES = 40    # seconds the fake agent runs when nothing stops it, so a failing run leaves nothing for long
SOON = 20     # a stop that takes longer than this waited for the agent


# What the shim starts. Line n of plan.txt says how start n behaves: "reply" answers at once, "hang" never reads its
# stdin and holds the output pipes for LIVES seconds, "limit" is a hang that first reports a 429 on stderr.
# A hanging agent has a child of its own; both add to a tick file while they live.
AGENT = r"""
import json, os, subprocess, sys, time
home = os.path.dirname(os.path.abspath(__file__))
def tick(name):
    end = time.time() + LIVES
    while time.time() < end:
        with open(os.path.join(home, name), "a") as f:
            f.write("tick\n")
        time.sleep(0.1)
if sys.argv[1:] == ["child"]:
    tick("child-ticks.txt")
    sys.exit()
with open(os.path.join(home, "starts.txt"), "a+") as f:
    f.write("start\n")
    f.flush()
    f.seek(0)
    n = len(f.readlines())
plan = open(os.path.join(home, "plan.txt")).read().split()
mode = plan[min(n, len(plan)) - 1]
if mode == "reply":
    sys.stdin.buffer.read()
    print(json.dumps({"type": "result", "is_error": False, "subtype": "success", "result": "OK", "num_turns": 1,
                      "total_cost_usd": 0.01, "usage": {"input_tokens": 700}}))
    sys.exit()
if mode == "limit":
    print("429 Too Many Requests; retrying", file=sys.stderr, flush=True)
subprocess.Popen([sys.executable, os.path.abspath(__file__), "child"], stdin=subprocess.DEVNULL)
tick("agent-ticks.txt")
""".replace("LIVES", str(LIVES))


# Runs a launcher's main() and, once the agent's child lives, interrupts it as Ctrl+C does.
INTERRUPT = r"""
import _thread, os, sys, threading, time
launcher, ticks = sys.argv[1:3]
sys.path.insert(0, os.path.dirname(launcher))
name = os.path.basename(launcher)[:-3]
module = __import__(name)
def interrupt():
    while not os.path.exists(ticks):
        time.sleep(0.05)
    _thread.interrupt_main()
threading.Thread(target=interrupt, daemon=True).start()
sys.argv = sys.argv[:1] + sys.argv[3:]
sys.exit(module.main())
"""


class Fake:
    def __init__(self, tmp: Path):
        self.tmp, self.home = tmp, tmp / "npm"
        self.home.mkdir()
        agent = self.home / "agent.py"
        agent.write_text(AGENT, encoding="utf-8")
        if os.name == "nt":
            self.shim = self.home / "claude.cmd"
            self.shim.write_text(f'@echo off\n"{sys.executable}" "{agent}"\n', encoding="utf-8")
        else:
            self.shim = self.home / "claude"
            self.shim.write_text(f'#!/bin/sh\n"{sys.executable}" "{agent}"\nexit $?\n', encoding="utf-8")
            self.shim.chmod(0o755)
        self.env = {**os.environ, "PATH": str(self.home) + os.pathsep + os.environ["PATH"],
                    "CLAUDE_CONFIG_DIR": str(tmp / "login"), "PYTHONDONTWRITEBYTECODE": "1"}
        (tmp / "steps.md").write_text("Summarise.", encoding="utf-8")
        self.work = tmp / "work"
        self.work.mkdir()

    def plan(self, *modes: str) -> None:
        (self.home / "plan.txt").write_text("\n".join(modes), encoding="utf-8")

    def starts(self) -> int:
        return len((self.home / "starts.txt").read_text().splitlines())

    def args(self, launcher: str, packets: int = 1) -> list[str]:
        common = ["--prompt-file", str(self.tmp / "steps.md"), "--model", "haiku", "--budget-usd", "1", "--jobs", "1"]
        if launcher == "run_tool_worker":
            return [*common, "--dirs", str(self.work), "--tools", "Read", "--out", str(self.tmp / "out.jsonl")]
        for n in range(packets):
            (self.work / f"{n}.md").write_text("the packet", encoding="utf-8")
        return [*common, "--packets-dir", str(self.work), "--out-dir", str(self.tmp / "answers")]

    def run(self, launcher: str, *args: str, interrupt: bool = False):
        """(exit code, stderr, seconds) of the launcher in its own process."""
        path = str(SCRIPTS / f"{launcher}.py")
        start = [sys.executable, "-c", INTERRUPT, path, str(self.home / "child-ticks.txt")] if interrupt else [sys.executable, path]
        t0 = time.monotonic()
        r = subprocess.run([*start, *args], env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=180, check=False)
        return r.returncode, r.stderr, time.monotonic() - t0

    def assert_stopped(self) -> None:
        files = [self.home / "agent-ticks.txt", self.home / "child-ticks.txt"]
        assert all(f.exists() for f in files), "the fake agent never got going, so this proves nothing"
        time.sleep(0.5)
        before = [f.stat().st_size for f in files]
        time.sleep(1)
        assert [f.stat().st_size for f in files] == before, "an agent process still runs"


@pytest.fixture
def fake(tmp_path):
    return Fake(tmp_path)


def test_oneshot_timeout_stops_the_agent_behind_a_shim(fake):
    fake.plan("reply", "hang")
    code, err, seconds = fake.run("run_oneshot", *fake.args("run_oneshot"), "--timeout", "5")
    row = json.loads((fake.tmp / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert seconds < SOON, f"waited {seconds:.0f}s for an agent with --timeout 5"
    assert code == 10 and row["error"] == "timed out after 5s" and row["cost_known"] is False, err
    fake.assert_stopped()


def test_oneshot_timeout_holds_when_the_agent_never_reads_a_large_prompt(fake):
    # On Windows the prompt is written before the clock is looked at, and a full pipe blocks that write.
    fake.plan("reply", "hang")
    args = fake.args("run_oneshot")
    (fake.work / "0.md").write_text("x" * 500_000, encoding="utf-8")
    code, err, seconds = fake.run("run_oneshot", *args, "--timeout", "5")
    assert seconds < SOON, f"waited {seconds:.0f}s for an agent with --timeout 5"
    assert code == 10 and "timed out after 5s" in err
    fake.assert_stopped()


@pytest.mark.parametrize("launcher", ["run_oneshot", "run_tool_worker"])
def test_probe_timeout_stops_the_agent_behind_a_shim(fake, launcher):
    fake.plan("hang")
    code, err, seconds = fake.run(launcher, *fake.args(launcher), "--timeout", "5")
    assert seconds < SOON, f"waited {seconds:.0f}s for a load check with --timeout 5"
    assert code == 12 and "probe worker failed" in err and fake.starts() == 1, err
    fake.assert_stopped()


def test_a_probe_stuck_on_a_limit_says_so(fake):
    fake.plan("limit")
    check = bare.probe([str(fake.shim)], env=bare.worker_env(), timeout=5)
    assert "timed out" in check["error"] and check["limit_hit"] is True, check
    fake.assert_stopped()


@pytest.mark.parametrize("launcher", ["run_oneshot", "run_tool_worker"])
def test_interrupt_during_the_probe_stops_the_agent(fake, launcher):
    fake.plan("hang")
    code, err, seconds = fake.run(launcher, *fake.args(launcher), interrupt=True)
    assert seconds < SOON, f"the interrupt waited {seconds:.0f}s"
    assert code != 0 and "KeyboardInterrupt" in err and fake.starts() == 1, err
    fake.assert_stopped()


def test_interrupt_during_a_oneshot_batch_stops_the_agent_and_starts_no_other(fake):
    fake.plan("reply", "hang", "reply")
    code, err, seconds = fake.run("run_oneshot", *fake.args("run_oneshot", packets=3), interrupt=True)
    assert seconds < SOON, f"the interrupt waited {seconds:.0f}s"
    assert code != 0 and "KeyboardInterrupt" in err, err
    assert fake.starts() == 2, "packets were still sent after the interrupt"
    fake.assert_stopped()


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("plan", [["hang"], ["reply", "hang"]])
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_a_signal_to_the_oneshot_launcher_stops_the_agent(fake, plan, name):
    fake.plan(*plan)
    launcher = subprocess.Popen([sys.executable, str(SCRIPTS / "run_oneshot.py"), *fake.args("run_oneshot")], env=fake.env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.monotonic() + SOON
        while not (fake.home / "child-ticks.txt").exists() and time.monotonic() < end:
            time.sleep(0.05)
        launcher.send_signal(getattr(signal, name))
        launcher.wait(SOON)
    finally:
        launcher.kill()
        launcher.wait()
    fake.assert_stopped()


@pytest.fixture
def posix(monkeypatch):
    """The launchers take their POSIX signal path on any system. Windows has no SIGHUP, so SIGBREAK, a real signal
    here, stands in for it. Handlers are really installed and put back."""
    signals = SimpleNamespace(**vars(signal))
    signals.SIGHUP = getattr(signal, "SIGHUP", None) or signal.SIGBREAK
    for module in (bare, tw):
        monkeypatch.setattr(module, "os", SimpleNamespace(**{**vars(os), "name": "posix"}))
        monkeypatch.setattr(module, "signal", signals, raising=False)
    old = {sig: signal.getsignal(sig) for sig in (signals.SIGHUP, signal.SIGTERM)}
    yield signals
    for sig, handler in old.items():
        signal.signal(sig, handler)


def in_block(look, monkeypatch, tmp_path):
    with bare.exit_on_signals():
        look()


def in_discovery(look, monkeypatch, tmp_path):
    monkeypatch.setattr(tw, "listed_skills", lambda cmd, folder: look() or ["keep"])
    tw.discover_hidden([], [tmp_path], ["keep"], 1)


def in_wave(look, monkeypatch, tmp_path):
    monkeypatch.setattr(tw, "probe", lambda *a: {"input_tokens": 1, "cost_usd": 0})
    monkeypatch.setattr(tw, "run_one", lambda *a: look() or {"ok": True, "cost_usd": 0, "turns": 1, "error": None})
    a = argparse.Namespace(skill=[], timeout=5, max_overhead_tokens=10, out=None, pulse_seconds=0, key_file=None,
                           jobs=1, per_key=None, control=None)
    assert tw.run_all(a, [], [tmp_path], [], "task") == 0


@pytest.mark.parametrize("run", [in_block, in_discovery, in_wave])
@pytest.mark.parametrize("ignored", [("SIGHUP",), ("SIGTERM",), ()])
def test_a_signal_already_ignored_stays_ignored(posix, monkeypatch, tmp_path, run, ignored):
    # nohup starts a launcher with SIGHUP ignored. Taking it over made a closed terminal kill the paid agents.
    before = {name: signal.SIG_IGN if name in ignored else signal.SIG_DFL for name in ("SIGHUP", "SIGTERM")}
    for name, handler in before.items():
        signal.signal(getattr(posix, name), handler)
    seen = []

    def handlers():
        return {name: signal.getsignal(getattr(posix, name)) for name in before}

    run(lambda: seen.append(handlers()), monkeypatch, tmp_path)
    assert seen == [{name: signal.SIG_IGN if name in ignored else bare._exit_on_signal for name in before}]
    assert handlers() == before


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("launcher", ["run_oneshot", "run_tool_worker"])
def test_a_batch_under_nohup_survives_a_closed_terminal(fake, launcher):
    fake.plan("reply", "hang")
    proc = subprocess.Popen([sys.executable, str(SCRIPTS / f"{launcher}.py"), *fake.args(launcher)], env=fake.env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))   # as nohup does
    try:
        end = time.monotonic() + SOON
        while not (fake.home / "child-ticks.txt").exists() and time.monotonic() < end:
            time.sleep(0.05)
        proc.send_signal(signal.SIGHUP)
        time.sleep(2)
        assert proc.poll() is None, "the hang-up ended the launcher"
        proc.send_signal(signal.SIGTERM)   # not ignored, so it still stops the agent
        proc.wait(SOON)
    finally:
        proc.kill()
        proc.wait()
    fake.assert_stopped()


# Stands in for claude in a one-shot probe: one result event whose start load is nearly all cache tokens.
CACHED_ONESHOT = r"""
import json
usage = {"input_tokens": 4, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 40000}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "OK", "usage": usage,
                  "total_cost_usd": 0.01}))
"""


def test_probe_stopped_by_a_usage_limit_exits_11(monkeypatch, capsys, tmp_path):
    # Exit 11 tells the caller to wait and rerun; 12 for a limit would make it give the wave up.
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "limit")
    assert code == 11 and rows == [] and "usage limit" in err, err


def test_oneshot_load_check_counts_cached_tokens(monkeypatch, capsys, tmp_path):
    # 4 + 3,000 + 40,000 = 43,004 through run_oneshot's own probe: input_tokens alone would pass the 3,000 limit.
    (tmp_path / "p.md").write_text("packet", encoding="utf-8")
    (tmp_path / "steps.md").write_text("Read it.", encoding="utf-8")
    started = []
    monkeypatch.setattr(ro.shutil, "which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(ro, "oneshot_cmd", lambda *a, **k: [sys.executable, "-c", CACHED_ONESHOT])
    monkeypatch.setattr(ro, "run_one", lambda *a, **k: started.append(a) or
                        {"ok": True, "seconds": 0, "input_tokens": 3000, "output_tokens": 1, "cost_usd": 0})
    code = ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "p.md"), "--model", "haiku",
                    "--budget-usd", "0.1"])
    err = capsys.readouterr().err
    assert code == 12 and started == [] and "43004" in err, err


def test_one_agent_is_left_when_free_memory_is_nearly_gone():
    # (2100 - 2000) / 300 rounds down to 0 agents; a setting of 0 is refused as --jobs.
    got, notes = cal.settings(16, 2_100, 0.6, False, "no_tools")
    assert got == {"low": 1, "middle": 1, "upper": 1}
    assert any("Free memory (2100 MB) is below" in n for n in notes)
    assert cal.settings(16, 500, 0.6, False)[0] == {"low": 1, "middle": 1, "upper": 1}      # less free than the spare


def test_one_agent_is_left_when_battery_saver_halves_a_tiny_machine():
    assert cal.settings(1, 8_000, 0.9, True)[0] == {"low": 1, "middle": 1, "upper": 1}       # 1 // 2 is 0
    assert cal.settings(1, 8_000, 0.2, False)[0] == {"low": 1, "middle": 1, "upper": 1}      # throttled
    assert cal.settings(1, 8_000, 0.9, True, "no_tools")[0] == {"low": 1, "middle": 1, "upper": 1}


def test_every_worker_is_read_as_utf8_whatever_the_locale(tmp_path, monkeypatch):
    """Where the locale is already UTF-8, decoded text cannot show a dropped encoding: look at what Popen is given."""
    real, seen = subprocess.Popen, []

    def spy(args, *rest, **kwargs):
        if list(args[:2]) == [sys.executable, "-c"]:   # the stand-in workers only, not taskkill
            seen.append(kwargs.get("encoding"))
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(bare.subprocess, "Popen", spy)
    packet = tmp_path / "p.md"
    packet.write_text("note", encoding="utf-8")
    oneshot = [sys.executable, "-c", ONESHOT_CHILD]

    assert tw.run_one(STDIN_CMD, tmp_path, "do it", 60)["report"]
    assert tw.probe(STDIN_CMD, tmp_path, 60)["input_tokens"] == 7
    assert tw.listed_skills(FAKE_CMD, tmp_path, 60)
    assert ro.run_one(oneshot, bare.worker_env(), "task", packet, tmp_path / "a.md", 60)["ok"]
    assert ro.probe(oneshot, bare.worker_env(), 60)["input_tokens"] == 7

    assert seen == ["utf-8"] * 5


def test_a_mac_with_its_own_paths_never_reads_sysfs(monkeypatch):
    """on_mac fakes only pmset for its Mac cases: that holds only while no sysfs reader is reached on darwin."""
    def host_sysfs(*args, **kwargs):
        raise AssertionError("the host's /sys was read for a Mac")

    got, calls = test_calibrate.on_mac(monkeypatch, test_calibrate.BATTERY, test_calibrate.LOW, lambda cal: cal.power(), linux_power=host_sysfs)
    assert got == {"on_mains": False, "battery_saver": True}
    assert calls == 2
    notes = test_calibrate.on_mac(monkeypatch, test_calibrate.BATTERY, test_calibrate.LOW, lambda cal: cal.reading(False), linux_power=host_sysfs)[0]["notes"]
    assert any("Running on battery" in n for n in notes)


class OneshotMainWorkerEnv(Base):
    def test_main_gives_the_worker_the_allow_list_and_the_pass_env_name(self):
        probed = {}
        (self.dir / "s.md").write_text("s", encoding="utf-8")
        (self.dir / "p.md").write_text("p", encoding="utf-8")
        out = self.dir / "out"

        def probe(cmd, env, timeout):   # the probe passes, so main goes on to start the worker
            probed["env"] = env
            return {"input_tokens": 7, "cost_usd": None}

        with mock.patch.object(ro, "probe", probe), \
                mock.patch.object(ro, "oneshot_cmd", lambda *a: [sys.executable, "-c", ONESHOT_CHILD]), \
                mock.patch.object(ro.shutil, "which", lambda name: "/usr/bin/claude"), \
                mock.patch("sys.stderr"):
            code = ro.main(["--prompt-file", str(self.dir / "s.md"), "--packet", str(self.dir / "p.md"),
                               "--model", "haiku", "--budget-usd", "1", "--out-dir", str(out),
                               "--pass-env", "MY_EXTRA", "--pass-env", "CLAUDECODE"])
        self.assertEqual(code, 0)
        answer, = (p for p in out.glob("*.md"))
        # GH_TOKEN, the session's own names and the rest are in os.environ here (Base), so a full copy shows.
        self.check_env(json.loads(answer.read_text(encoding="utf-8"))["env"], extra_passed=True)
        self.check_env((n.upper() for n in probed["env"]), extra_passed=True)
