"""Offline tests: every claude start, the load check included, is stopped as a whole process tree on --timeout and on
Ctrl+C, also behind an npm shim. No claude call: `claude` is a fake shim (claude.cmd on Windows, a shell script
elsewhere) that starts a long-lived Python child, as npm's shim starts node. Both launchers run as real processes.
Run with: python -m pytest -q test_stop_tree.py
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bare  # noqa: E402
import run_tool_worker as tw  # noqa: E402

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
        path = str(HERE / f"{launcher}.py")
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
    launcher = subprocess.Popen([sys.executable, str(HERE / "run_oneshot.py"), *fake.args("run_oneshot")], env=fake.env,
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
    proc = subprocess.Popen([sys.executable, str(HERE / f"{launcher}.py"), *fake.args(launcher)], env=fake.env,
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
