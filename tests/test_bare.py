"""Tests for bare.py. Offline."""
import _thread
import contextlib
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import bare

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


def test_429_counts_only_as_a_standalone_number():
    ordinary = (
        "prompt is too long: 214290 tokens > 200000 maximum",
        "prompt is too long: 214,429 tokens > 200,000 maximum",
        "(node:14298) [DEP0040] DeprecationWarning: punycode is deprecated",
        "request req_011CV429ab failed",
        "stopped after 4290ms",
    )
    for text in ordinary:
        stdout = json.dumps({"type": "result", "is_error": True, "result": text})
        assert not bare.limit_hit(text, ""), text
        assert not bare.limit_hit("", stdout), text

    limits = (
        "429",
        "API Error: 429 Too Many Requests",
        "API Error (status=429).",
        "The server answered 429.",
        '{"status":429,"message":"slow down"}',
        "error_429",
        "usage limit",
        "quota exceeded",
    )
    for text in limits:
        stdout = json.dumps({"type": "result", "is_error": True, "result": text})
        assert bare.limit_hit(text, ""), text
        assert bare.limit_hit("", stdout), text
    assert bare.limit_hit("", json.dumps({"type": "assistant", "error_status": 429}))


# Offline test: a load-check probe whose worker cannot be started reports an error instead of raising.
def test_probe_reports_a_worker_that_cannot_start(tmp_path):
    env = dict(os.environ)
    missing = tmp_path / "missing"
    cases = (
        ([str(tmp_path / "no-such-claude")], tmp_path),   # the command does not exist
        ([sys.executable, "-c", "pass"], missing),        # the working folder does not exist
    )
    for cmd, cwd in cases:
        result = bare.probe(cmd, env=env, timeout=30, cwd=cwd)
        assert set(result) == {"error", "limit_hit"}
        assert result["error"].startswith("probe worker failed: ")
        assert result["limit_hit"] is False


def test_repeat_signal_does_not_abandon_trees(monkeypatch):
    # Windows has no SIGHUP; SIGBREAK stands in for it, so the POSIX path runs there too.
    hup = getattr(signal, "SIGHUP", None) or signal.SIGBREAK
    monkeypatch.setattr(signal, "SIGHUP", hup, raising=False)
    monkeypatch.setattr(bare, "os", SimpleNamespace(name="posix"))
    term, intr = signal.SIGTERM, signal.SIGINT
    before = [signal.getsignal(s) for s in (term, hup, intr)]

    def run(first, repeat, nested, cleanup_inside):
        killed, sent = set(), []

        class Tree:
            def kill(self):
                killed.add(self)
                if not sent:   # the repeat arrives while the first tree is being stopped
                    sent.append(signal.getsignal(repeat))
                    if sent[0] is not signal.SIG_DFL:   # the default would end pytest itself
                        signal.raise_signal(repeat)

        trees = {Tree(), Tree(), Tree()}
        monkeypatch.setattr(bare, "LIVE_TREES", trees)
        monkeypatch.setattr(bare, "STOPPING", threading.Event())
        with pytest.raises((SystemExit, KeyboardInterrupt)):
            try:
                with bare.exit_on_signals():
                    try:
                        with bare.exit_on_signals() if nested else contextlib.nullcontext():
                            signal.raise_signal(first)
                    finally:
                        if cleanup_inside:
                            bare.kill_all_trees()
            finally:
                if not cleanup_inside:
                    bare.kill_all_trees()
        assert killed == trees
        assert sent[0] is not signal.SIG_DFL
        assert bare.STOPPING.is_set()
        assert [signal.getsignal(s) for s in (term, hup, intr)] == before

    for cleanup_inside in (True, False):
        for nested in (False, True):
            for first, repeat in ((term, term), (term, hup), (intr, term), (intr, hup), (intr, intr), (term, intr)):
                run(first, repeat, nested, cleanup_inside)


def test_probe_without_token_count_is_an_error(monkeypatch, tmp_path):
    reply = {}

    def fake_run_tree(cmd, **kwargs):
        return subprocess.CompletedProcess(cmd, 0, reply["stdout"], reply["stderr"])

    monkeypatch.setattr(bare, "run_tree", fake_run_tree)

    def run(outer, stderr="", **kwargs):
        reply.update(stdout=json.dumps(outer), stderr=stderr)
        return bare.probe(["claude"], env={}, timeout=5, cwd=tmp_path, **kwargs)

    # The finding's own two examples.
    got = run({})
    assert "error" in got and "input_tokens" not in got and got["limit_hit"] is False
    limited = {"type": "error", "error": {"type": "rate_limit_error"}}
    got = run(limited)
    assert "error" in got and "input_tokens" not in got and got["limit_hit"] is True

    assert run({"type": "error", "error": {"type": "api_error"}})["limit_hit"] is False
    assert run({}, stderr="usage limit reached")["limit_hit"] is True

    # Usage that is missing, of the wrong type, or only partly readable.
    for usage in (None, "none", [1], {}, {"input_tokens": "n/a"}, {"input_tokens": [5]},
                  {"input_tokens": float("inf")}, {"input_tokens": 3, "cache_read_input_tokens": "n/a"}):
        outer = {"type": "result", "subtype": "success", "usage": usage}
        assert bare.load_tokens(outer) == 0, usage
        got = run(outer)
        assert "error" in got and "input_tokens" not in got, usage
        assert got["limit_hit"] is False

    # A read callback that returns an event other than the result.
    event = {"type": "assistant", "usage": {"input_tokens": 5}}
    got = run(event, read=lambda stdout: event)
    assert "error" in got and "input_tokens" not in got

    # An error event inside a longer stream may have been retried, so it still does not count as a limit.
    good = {"type": "result", "subtype": "success", "total_cost_usd": 0.01,
            "usage": {"input_tokens": 3, "cache_read_input_tokens": 40}}
    assert bare.limit_hit("", json.dumps(limited) + "\n" + json.dumps(good)) is False

    assert run(good) == {"input_tokens": 43, "cost_usd": 0.01}
    assert run({"usage": {"input_tokens": 7}}) == {"input_tokens": 7, "cost_usd": None}


def test_hit_your_limit_without_word():
    text = "You've hit your limit \u00b7 resets 3pm (Europe/Berlin)"
    # on stderr
    assert bare.limit_hit(text, "")
    # in the CLI's error result on stdout
    out = json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": text})
    assert bare.limit_hit("", out)
    # the wording that already matched still does
    assert bare.limit_hit("You've hit your session limit \u00b7 resets 3pm", "")
    # an ordinary failure is still not a limit
    plain = json.dumps({"type": "result", "is_error": True, "result": "file not found"})
    assert not bare.limit_hit("boom", plain)


DEEP = "[" * 200000   # nested far past any CPython recursion limit


def test_deeply_nested_output_is_not_json(monkeypatch):
    # the whole output is deeply nested: not JSON, so no limit and no object
    assert bare.limit_hit(None, DEEP) is False
    assert bare._json_object(DEEP) is None
    # one unreadable stream line does not hide the error result on another line
    stream = '{"type": "result", "is_error": true, "result": "usage limit reached"}\n' + DEEP
    assert bare.limit_hit(None, stream) is True
    # probe returns its documented failure result instead of raising
    monkeypatch.setattr(bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, DEEP, ""))
    got = bare.probe(["worker"], env={}, timeout=5)
    assert got["error"].startswith("probe worker failed (exit 1)")
    assert got["limit_hit"] is False


CHILD = "import sys; sys.stdout.write(sys.stdin.buffer.read().hex())"


def test_prompt_newlines_reach_worker_unchanged(tmp_path, monkeypatch):
    class WindowsPipes(subprocess.Popen):
        """Popen whose text stdin translates \\n to \\r\\n, as the default wrapper does on Windows."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            if isinstance(self.stdin, io.TextIOWrapper):
                self.stdin = io.TextIOWrapper(self.stdin.detach(), encoding="utf-8", errors="replace",
                                              newline="\r\n", write_through=True)

    monkeypatch.setattr(bare.subprocess, "Popen", WindowsPipes)
    prompt = "first\nsecond\r\nthird\n"
    tree = bare.WorkerTree([sys.executable, "-c", CHILD], tmp_path, bare.worker_env())
    try:
        tree.proc.stdin.write(prompt)
        tree.proc.stdin.close()
        got = bytes.fromhex(tree.proc.stdout.read().strip())
        tree.proc.stdout.close()
        tree.proc.stderr.close()
        tree.proc.wait(timeout=30)
    finally:
        tree.kill()
        tree.close()
    assert got == prompt.encode("utf-8")


class _InterruptedLock:
    """Stands for a SIGTERM that arrives as close() reaches its kill step."""

    def __enter__(self):
        raise bare._SignalExit(143)

    def __exit__(self, *exc):
        return False


def test_close_interrupted_keeps_tree(monkeypatch):
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    monkeypatch.setattr(bare, "STOPPING", threading.Event())
    tree = bare.WorkerTree.__new__(bare.WorkerTree)   # no real process is started
    tree.job = None
    tree.lock = _InterruptedLock()
    tree._killpg = lambda: None
    killed = []
    tree.kill = lambda: killed.append(tree)
    bare.LIVE_TREES.add(tree)

    with pytest.raises(bare._SignalExit):
        tree.close()
    bare.kill_all_trees()   # what exit_on_signals does after the signal
    assert killed == [tree], "the interrupted close dropped the tree before its leftovers were killed"

    tree.lock = threading.Lock()   # an undisturbed close still lets go of the tree
    tree.close()
    assert tree not in bare.LIVE_TREES


# The worker starts a long-lived process that inherits its stdout and stderr, prints its answer and exits 0.
WORKER = '''
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=sys.stdout, stderr=sys.stderr)
print("answer")
'''


def test_leftover_holding_pipes_is_not_a_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(bare, "DRAIN_SECONDS", 2)
    script = tmp_path / "worker.py"
    script.write_text(WORKER, encoding="utf-8")
    try:
        proc = bare.run_tree([sys.executable, str(script)], cwd=tmp_path, env=dict(os.environ), timeout=15)
    except subprocess.TimeoutExpired:
        raise AssertionError("the worker ended with its answer, but run_tree waited for a leftover process and timed out")
    assert proc.returncode == 0
    assert proc.stdout.strip() == "answer"


def test_posix_tmpdir_and_locale_reach_worker(monkeypatch):
    # worker_env filters os.environ the same way on every platform, so setting the POSIX names shows the fault here.
    monkeypatch.setenv("TMPDIR", "/scratch/me/tmp")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    monkeypatch.setenv("LC_CTYPE", "en_US.UTF-8")
    monkeypatch.setenv("LANGUAGE", "en_US:en")
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("CLAUDECODE", "1")
    env = {k.upper(): v for k, v in bare.worker_env().items()}
    assert env.get("TMPDIR") == "/scratch/me/tmp"
    assert env.get("LANG") == "en_US.UTF-8"
    assert env.get("LC_ALL") == "en_US.UTF-8"
    assert env.get("LC_CTYPE") == "en_US.UTF-8"
    assert env.get("LANGUAGE") == "en_US:en"
    # the allow-list still keeps secrets and the session's own variables out
    assert "GH_TOKEN" not in env
    assert "CLAUDECODE" not in env
    assert env["BARE_AGENTS_WORKER"] == "1"


def test_posix_identity_env(monkeypatch):
    monkeypatch.setenv("USER", "alex")
    monkeypatch.setenv("LOGNAME", "alex")
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("GH_TOKEN", "secret")
    env = bare.worker_env()
    assert env.get("USER") == "alex"
    assert env.get("LOGNAME") == "alex"
    assert env.get("SHELL") == "/bin/zsh"
    assert "GH_TOKEN" not in env   # secrets still stay out of the worker
    assert env["BARE_AGENTS_WORKER"] == "1"


def test_posix_temp_user_locale_reach_worker(tmp_path, monkeypatch):
    posix = {"TMPDIR": str(tmp_path), "USER": "sam", "LOGNAME": "sam", "LANG": "en_US.UTF-8",
             "LC_ALL": "en_US.UTF-8", "LC_CTYPE": "en_US.UTF-8"}
    for name, value in posix.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("CLAUDECODE", "1")

    env = bare.worker_env()

    missing = sorted(name for name in posix if env.get(name) != posix[name])
    assert not missing, f"worker_env dropped POSIX names: {missing}"
    # The allow-list still keeps secrets and the session's own variables out.
    assert "GH_TOKEN" not in env
    assert "CLAUDECODE" not in env
    assert env["BARE_AGENTS_WORKER"] == "1"


PID = 4242


def gone(alive, limit=10.0, pause=0.05):
    """Poll, bounded, until alive() is false. A fixed sleep lets a leftover that is slow to start pass as stopped."""
    end = time.monotonic() + limit
    while alive():
        if time.monotonic() >= end:
            return False
        time.sleep(pause)
    return True


def alive(pid):
    """POSIX only: os.kill(pid, 0) asks there, and ends the process on Windows."""
    try:
        os.waitpid(pid, os.WNOHANG)   # an orphan handed to this process (pytest as PID 1) stays a zombie until collected
    except ChildProcessError:
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_reused_group_is_not_killed(tmp_path, monkeypatch):
    """A collected worker's pid may belong to a stranger: its group is spared, real leftovers are still stopped."""
    if os.name == "posix":   # real processes: a leftover of a collected worker is still stopped
        note = tmp_path / "leftover.pid"
        # The worker names its leftover before it ends, so the pid is known however slowly the leftover starts.
        worker = ("import pathlib, subprocess, sys; n = subprocess.DEVNULL; "
                  "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], stdin=n, stdout=n, stderr=n); "
                  f"pathlib.Path({str(note)!r}).write_text(str(p.pid), encoding='ascii')")
        done = bare.run_tree([sys.executable, "-c", worker], cwd=tmp_path, env=bare.worker_env(), timeout=60)
        assert done.returncode == 0
        pid = int(note.read_text(encoding="ascii"))
        stopped = gone(lambda: alive(pid))
        if not stopped:
            os.kill(pid, signal.SIGKILL)   # do not leave it behind for two minutes
        assert stopped, "the worker's leftover was not stopped"

    # Simulated process table: only bare's own view of os and signal is replaced, not the global modules.
    pids, groups, killed = set(), set(), []

    def kill(pid, sig):
        assert sig == 0, "only an existence check is expected"
        if pid not in pids:
            raise ProcessLookupError(pid)

    def killpg(pgid, sig):
        if pgid not in groups:
            raise ProcessLookupError(pgid)
        killed.append(pgid)

    monkeypatch.setattr(bare, "os", SimpleNamespace(name="posix", kill=kill, killpg=killpg))
    monkeypatch.setattr(bare, "signal", SimpleNamespace(SIGKILL=9))

    def stopped(action, returncode, live_pids, live_groups):
        pids.clear()
        groups.clear()
        killed.clear()
        pids.update(live_pids)
        groups.update(live_groups)
        tree = bare.WorkerTree.__new__(bare.WorkerTree)
        tree.lock = threading.Lock()
        tree.job = None
        tree.proc = SimpleNamespace(pid=PID, returncode=returncode, kill=lambda: None)
        getattr(tree, action)()
        return list(killed)

    for action in ("close", "kill"):
        # collected, and a stranger now leads a group with the same number
        assert stopped(action, 0, {PID}, {PID}) == [], f"{action}() killed an unrelated process group"
        # collected, but something the worker started is still in its group
        assert stopped(action, 0, set(), {PID}) == [PID]
        # collected, and nothing is left
        assert stopped(action, 0, set(), set()) == []
        # not collected: the pid is still the worker's own
        assert stopped(action, None, {PID}, {PID}) == [PID]


class _Child:
    """Stands for a worker that fork has already started."""
    pid = 0
    returncode = 0
    stdin = types.SimpleNamespace(reconfigure=lambda **kw: None)

    def __init__(self):
        self.killed = False

    def poll(self):
        return 0

    def kill(self):
        self.killed = True

    def communicate(self, input=None):
        return "", ""


def test_signal_during_popen_still_stops_worker(monkeypatch):
    started = []

    def fake_popen(*args, **kwargs):
        child = _Child()
        started.append(child)                     # the fork has happened: the worker runs
        if threading.current_thread() is threading.main_thread():
            raise KeyboardInterrupt               # the signal lands in the main thread, inside Popen
        _thread.interrupt_main()                  # a signal raises only in the main thread
        return child

    monkeypatch.setattr(bare.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(bare, "_windows_job", lambda pid: None)
    monkeypatch.setattr(bare.WorkerTree, "_killpg", lambda self: None)
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    monkeypatch.setattr(bare, "STOPPING", threading.Event())

    with pytest.raises(KeyboardInterrupt):
        bare.probe(["claude"], env={}, timeout=5)

    assert len(started) == 1
    assert started[0].killed, "a worker started just as the stop arrived was left running"


def test_sigquit_stops_workers(monkeypatch):
    handlers = {}
    fake = types.SimpleNamespace(SIGTERM=15, SIGHUP=1, SIGQUIT=3, SIGKILL=9, SIG_IGN=object(), SIG_DFL=object())
    fake.getsignal = lambda sig: handlers.get(sig, fake.SIG_DFL)

    def set_handler(sig, handler):
        previous = handlers.get(sig, fake.SIG_DFL)
        handlers[sig] = handler
        return previous

    fake.signal = set_handler
    stopped = []
    monkeypatch.setattr(bare, "signal", fake)
    monkeypatch.setattr(bare, "os", types.SimpleNamespace(name="posix"))   # only bare sees POSIX, not pytest
    monkeypatch.setattr(bare, "kill_all_trees", lambda: stopped.append(True))

    with pytest.raises(SystemExit) as caught:
        with bare.exit_on_signals():
            handler = fake.getsignal(fake.SIGQUIT)
            assert handler is not fake.SIG_DFL, "SIGQUIT keeps its default action: the launcher dies and workers run on"
            handler(fake.SIGQUIT, None)   # the user presses Ctrl+\

    assert caught.value.code == 128 + fake.SIGQUIT
    assert stopped == [True]   # the worker trees were stopped on the way out
    assert fake.getsignal(fake.SIGQUIT) is fake.SIG_DFL   # the old handler is back after the block


@pytest.mark.parametrize("text", [
    "    at run (cli.js:429:17)",
    "request took 429 ms",
    "SyntaxError on line 429",
    "received 429 bytes",
    "src/a.c:429: error: expected ';'",
    "OSError: [Errno 122] Disk quota exceeded",
    "you exceeded your disk quota",
    "error: call of overloaded function is ambiguous",
])
def test_ordinary_failure_is_not_a_limit(text):
    assert bare.limit_hit(text, "") is False


@pytest.mark.parametrize("text", [
    'API Error: 429 {"type":"error"}',
    "Error code: 429 - {'error': {}}",
    "Request failed with status code 429",
    "HTTP/1.1 429",
    '{"status": 429}',
    "429 status code (no body)",
    "Too Many Requests (429)",
    "429 Too Many Requests",
    "the server returned 429",
    "RateLimitError: slow down",
    "OverloadedError: try later",
    "API Error: 529 Overloaded",
    '{"type":"overloaded_error"}',
    "You exceeded your current quota",
    "Quota exceeded for requests per minute",
    "insufficient_quota",
    "You've hit your weekly limit",
])
def test_real_limit_is_recognised(text):
    assert bare.limit_hit(text, "") is True


def test_numeric_error_status_in_stdout_is_a_limit():
    out = json.dumps({"type": "result", "is_error": True, "error_status": 429})
    assert bare.limit_hit("", out) is True


class FakeProc:
    pid = 4242
    returncode = None

    def __init__(self):
        self.killed = False

    def poll(self):
        return None

    def kill(self):
        self.killed = True


@pytest.mark.skipif(bare.os.name != "nt", reason="the taskkill fallback is Windows only")
@pytest.mark.parametrize("kind", ["stalled", "missing"])
def test_failed_taskkill_still_kills_the_worker(monkeypatch, capsys, kind):
    seen = {}

    def fake_run(args, **kwargs):
        seen.update(kwargs)
        if kind == "stalled":
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout") or 0)
        raise FileNotFoundError("taskkill")

    monkeypatch.setattr(bare.subprocess, "run", fake_run)
    monkeypatch.setattr(bare, "_WARNED", set())
    tree = bare.WorkerTree.__new__(bare.WorkerTree)
    tree.lock = threading.Lock()
    tree.job = None
    tree.proc = FakeProc()
    tree.kill()
    assert seen["timeout"] > 0
    assert tree.proc.killed
    assert "taskkill failed" in capsys.readouterr().err


class FakeTree:
    def __init__(self, error=None):
        self.error = error
        self.killed = False

    def kill(self):
        if self.error is not None:
            raise self.error
        self.killed = True


def test_one_failing_tree_does_not_spare_the_others(monkeypatch):
    bad, good = FakeTree(RuntimeError("cannot stop")), FakeTree()
    monkeypatch.setattr(bare, "LIVE_TREES", [bad, good])
    monkeypatch.setattr(bare, "STOPPING", threading.Event())
    with pytest.raises(RuntimeError, match="cannot stop"):
        bare.kill_all_trees()
    assert good.killed


# a local disk, memory or storage fault is not a model usage limit.
@pytest.mark.parametrize("text", [
    "OSError: [Errno 69] Disc quota exceeded",
    "Not enough quota is available to process this command",
    "write failed: file size limit reached",
    "DOMException [QuotaExceededError]",
])
def test_local_quota_fault_read_as_usage_limit(text):
    assert bare.limit_hit(text, "") is False


@pytest.mark.parametrize("text", [
    "5-hour limit reached ∙ resets 3pm", "Weekly limit reached", "Claude usage limit reached",
    "You exceeded your current quota", "Quota exceeded for requests per minute", "insufficient_quota",
])
def test_usage_limits_are_still_recognised(text):
    assert bare.limit_hit(text, "") is True


# the provider switch passes but the region, credential and proxy names do not; the user is told how to pass them.
def test_dropped_provider_names_get_no_hint(monkeypatch, capsys):
    # Every name the hint could list goes first: the machine's own AWS_DEFAULT_REGION or proxy must not decide this.
    for name in list(bare.os.environ):
        if re.fullmatch(r"AWS_.+|CLAUDE_CODE_USE_.+|CLOUD_ML_REGION|GOOGLE_.+|HTTPS?_PROXY|NO_PROXY|NODE_EXTRA_CA_CERTS",
                        name.upper()):
            monkeypatch.delenv(name)
    monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "s3cr3t-value")
    monkeypatch.setenv("HTTPS_PROXY", "http://user:pw@proxy:8080")
    monkeypatch.setattr(bare, "_WARNED", set())
    env = bare.worker_env()
    err = capsys.readouterr().err
    assert "--pass-env" in err and "AWS_REGION" in err and "AWS_SECRET_ACCESS_KEY" in err and "HTTPS_PROXY" in err
    assert "s3cr3t-value" not in err and "user:pw" not in err      # names only, never a value
    assert "AWS_SECRET_ACCESS_KEY" not in env and "HTTPS_PROXY" not in env   # still passed only on request
    monkeypatch.setattr(bare, "_WARNED", set())
    env = bare.worker_env(["AWS_REGION", "AWS_SECRET_ACCESS_KEY", "https_proxy"])
    assert capsys.readouterr().err == "" and env["AWS_REGION"] == "eu-west-1"


def test_no_hint_without_a_provider_switch(monkeypatch, capsys):
    for name in list(bare.os.environ):
        if re.fullmatch(r"CLAUDE_CODE_USE_.+|HTTPS?_PROXY|NO_PROXY|NODE_EXTRA_CA_CERTS", name.upper()):
            monkeypatch.delenv(name)
    monkeypatch.setenv("AWS_REGION", "eu-west-1")
    monkeypatch.setenv("CLOUD_ML_REGION", "europe-west1")
    monkeypatch.setattr(bare, "_WARNED", set())
    bare.worker_env()
    assert capsys.readouterr().err == ""


# a full model ID with a digit-first family, a -latest tail, or a Bedrock or Vertex form is a model ID.
@pytest.mark.parametrize("name", [
    "claude-3-5-haiku-20241022", "claude-3-7-sonnet-20250219", "claude-3-5-sonnet-latest",
    "us.anthropic.claude-sonnet-4-20250514-v1:0", "claude-sonnet-4@20250514",
])
def test_full_model_id_refused(name):
    assert bare.check_model(name) == name


@pytest.mark.parametrize("name", ["", "gpt-5", "best", "opusplan", "sonnet[1m]", "claude-", "claude", "-claude-opus-5",
                                  "claude-opus-5 --dangerously-skip-permissions", "claude-opus-5\n"])
def test_other_names_are_still_refused(name):
    with pytest.raises(ValueError):
        bare.check_model(name)


# an event line is cut only at LF; JSON may carry these characters raw inside a string.
# Not VT, FF or a bare CR: strict JSON refuses a raw control character, so such a line never parsed either way.
@pytest.mark.parametrize("char", ["\u2028", "\u2029", "\x85"])
def test_limit_event_cut_at_a_line_separator(char):
    event = json.dumps({"type": "result", "is_error": True, "result": "Claude usage limit reached%sresets 3pm" % "@@"})
    stream = '{"type": "system", "subtype": "init"}\n' + event.replace("@@", char) + "\n"
    assert bare.limit_hit("", stream) is True


def test_crlf_stream_is_still_read():
    stream = '{"type": "system"}\r\n{"type": "result", "is_error": true, "result": "usage limit reached"}\r\n'
    assert bare.limit_hit("", stream) is True


# an answer whose outer bracket fails to parse gives nothing, not the object nested inside it.
@pytest.mark.parametrize("text", [
    '{"verdict": "fail", "detail": {"ok": true}, "summ',
    '{"verdict": "fail",, "detail": {"ok": true}}',
    'Answer: {"verdict": "fail" "detail": {"ok": true}} done',
    '[{"ok": true}, {"verdict": ]',
    '{"note": "a } in a string", "detail": {"ok": true},}',
])
def test_fragment_of_a_broken_answer_is_returned(text):
    assert bare.find_answer_object(text) == (None, None, -1, -1)


@pytest.mark.parametrize("text, want", [
    ('Template {DIR} then {"a": 1} end', {"a": 1}),
    ('- [x] done, see [the note]: {"a": {"b": [1, 2]}}', {"a": {"b": [1, 2]}}),
])
def test_prose_brackets_before_the_answer_are_still_passed(text, want):
    form, found, start, end = bare.find_answer_object(text)
    assert (form, found) == ("embedded", want) and json.loads(text[start:end]) == want


SLEEPER = "import time; time.sleep(60)"


class OnceBrokenLock:
    """Stands in for _LIVE_LOCK: the first use raises what a stop signal raises, later uses work."""

    def __init__(self):
        self.real, self.used = threading.Lock(), False

    def __enter__(self):
        if not self.used:
            self.used = True
            raise bare._SignalExit(130)
        return self.real.__enter__()

    def __exit__(self, *exc):
        return self.real.__exit__(*exc)


# a stop signal between Popen and the registration must not leave a running worker that no list holds.
def test_worker_outlives_an_interrupted_start(monkeypatch, tmp_path):
    made = []

    class Spy(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(bare.subprocess, "Popen", Spy)
    monkeypatch.setattr(bare, "_LIVE_LOCK", OnceBrokenLock())
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    try:
        with pytest.raises(bare._SignalExit):
            bare.WorkerTree([sys.executable, "-c", SLEEPER], tmp_path, dict(bare.os.environ))
        worker = made[0]
        try:
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        assert worker.poll() is not None, "the worker still runs after its start was interrupted"
        assert not bare.LIVE_TREES
    finally:
        for proc in made[:1]:
            proc.kill()
            proc.wait(timeout=10)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()


def _alive(pid: int) -> bool:
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=30)
    return f'"{pid}"' in out.stdout


# without a job object, what a worker that ended by itself left running is still stopped by close().
@pytest.mark.skipif(bare.os.name != "nt", reason="the taskkill fallback is Windows only")
def test_leftover_of_a_finished_worker_survives_close(monkeypatch, tmp_path):
    monkeypatch.setattr(bare, "_windows_job", lambda pid: None)
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    worker = ("import subprocess, sys\n"
              "child = subprocess.Popen([sys.executable, '-c', %r], stdin=subprocess.DEVNULL,"
              " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
              "print(child.pid, flush=True)\n" % SLEEPER)
    tree = bare.WorkerTree([sys.executable, "-c", worker], tmp_path, dict(bare.os.environ))
    out, _ = tree.proc.communicate(timeout=30)
    child = int(out.split()[-1])
    try:
        assert tree.proc.returncode == 0 and _alive(child)   # the worker ended by itself and left a child
        tree.close()
        end = time.monotonic() + 10
        while _alive(child) and time.monotonic() < end:
            time.sleep(0.2)
        assert not _alive(child), "the process the worker left running survived close()"
        assert tree not in bare.LIVE_TREES
    finally:
        subprocess.run(["taskkill", "/PID", str(child), "/T", "/F"], capture_output=True, timeout=30)


@pytest.mark.skipif(bare.os.name != "nt", reason="the taskkill fallback is Windows only")
def test_close_without_a_job_spares_processes_the_worker_did_not_start(monkeypatch, tmp_path):
    monkeypatch.setattr(bare, "_windows_job", lambda pid: None)
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    other = subprocess.Popen([sys.executable, "-c", SLEEPER], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    try:
        tree = bare.WorkerTree([sys.executable, "-c", "pass"], tmp_path, dict(bare.os.environ))
        tree.proc.communicate(timeout=30)
        tree.close()
        time.sleep(1)
        assert other.poll() is None
    finally:
        other.kill()
        other.wait(timeout=10)


# A bracket in the prose around a good answer is not the answer's own outer bracket.
@pytest.mark.parametrize("text, want", [
    ('{"verdict": "pass"}\nNote: x lies in [0, 1) only.', {"verdict": "pass"}),
    ('Note: x lies in [0, 1) only.\n{"verdict": "pass"}', {"verdict": "pass"}),
    ('I used the pattern [^"]+ to match. {"verdict": "pass"}', {"verdict": "pass"}),
    ('[5" pipe] {"a": 1}', {"a": 1}),
    ('{"a": 1} then fill in {name', {"a": 1}),
    ('Open [{DIR] first. {"a": 1}', {"a": 1}),
])
def test_prose_bracket_loses_a_good_answer(text, want):
    form, found, start, end = bare.find_answer_object(text)
    assert (form, found) == ("embedded", want) and json.loads(text[start:end]) == want


# paired quotes around a stray closer end the skip early; the object nested after it is still not the answer.
def test_stray_quoted_closer_hands_back_a_nested_object():
    text = '{"a": 1,, "note": "type "}" to close", "detail": {"ok": true}}'
    assert bare.find_answer_object(text) == (None, None, -1, -1)


@pytest.mark.parametrize("text", ['{"detail" {"ok": true}}', '{"a": "cut off {"ok": true}', '[1, {"ok": true}, 2 3]'])
def test_broken_answer_with_a_key_read_still_gives_nothing(text):
    assert bare.find_answer_object(text) == (None, None, -1, -1)


def test_a_broken_draft_before_a_whole_answer_is_skipped():
    assert bare.find_answer_object('Draft: {"a": 1,} Final: {"a": 2}')[:2] == ("embedded", {"a": 2})


# the browser's whole message, not only its name, is a storage fault.
@pytest.mark.parametrize("text", [
    "DOMException [QuotaExceededError]: The quota has been exceeded.",
    "Uncaught QuotaExceededError: Failed to execute 'setItem' on 'Storage': Setting the value of 'k' exceeded the quota.",
])
def test_browser_storage_message_read_as_usage_limit(text):
    assert bare.limit_hit(text, "") is False


def test_a_usage_limit_on_another_line_than_a_storage_fault_still_counts():
    assert bare.limit_hit("QuotaExceededError: The quota has been exceeded.\nYou exceeded your current quota", "") is True
    assert bare.limit_hit("QuotaExceededError in cache; rate limit hit", "") is True


# the worker stopped after an interrupted start must not keep its pipes open in the launcher.
def test_interrupted_start_leaves_the_pipes_open(monkeypatch, tmp_path):
    made = []

    class Spy(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr(bare.subprocess, "Popen", Spy)
    monkeypatch.setattr(bare, "_LIVE_LOCK", OnceBrokenLock())
    monkeypatch.setattr(bare, "LIVE_TREES", set())
    try:
        with pytest.raises(bare._SignalExit):
            bare.WorkerTree([sys.executable, "-c", SLEEPER], tmp_path, dict(bare.os.environ))
        worker = made[0]
        still_open = [name for name in ("stdin", "stdout", "stderr") if not getattr(worker, name).closed]
        assert still_open == []
    finally:
        for proc in made[:1]:
            proc.kill()
            proc.wait(timeout=10)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()


class FakeCall:
    """A kernel32 function: takes restype and argtypes like the real one, and returns what it is told to."""

    def __init__(self, run):
        self.run = run

    def __call__(self, *args):
        return self.run(*args)


class FakeKernel32:
    """Stands in for kernel32: the worker's creation time cannot be read. Counts snapshot handles."""

    def __init__(self):
        self.opened, self.closed = [], []
        for name in ("Process32FirstW", "Process32NextW", "OpenProcess", "GetProcessTimes"):
            setattr(self, name, FakeCall(lambda *args: 0))
        self.CreateToolhelp32Snapshot = FakeCall(lambda *args: self.opened.append(4242) or 4242)
        self.CloseHandle = FakeCall(lambda handle: self.closed.append(handle) or 1)


# the process snapshot is closed, or never made, when the worker's creation time cannot be read.
def test_snapshot_handle_leaks_when_the_worker_cannot_be_read(monkeypatch):
    fake = FakeKernel32()
    monkeypatch.setattr(bare.ctypes, "WinDLL", lambda *args, **kwargs: fake, raising=False)

    class Proc:
        pid, _handle = 4, 8

    found = bare._windows_leftovers(Proc())
    assert found == [] and fake.closed == fake.opened
