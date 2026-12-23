"""Offline tests for review items C107 to C113 in bare.py. Behavioural: each one calls the real function, and the two
process tests start only short-lived Python children. No claude call.
Run with: python -m pytest -q test_review_bare_code_bare_11.py
"""
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bare  # noqa: E402


# C107: a local disk, memory or storage fault is not a model usage limit.
@pytest.mark.parametrize("text", [
    "OSError: [Errno 69] Disc quota exceeded",
    "Not enough quota is available to process this command",
    "write failed: file size limit reached",
    "DOMException [QuotaExceededError]",
])
def test_reveals_bug_local_quota_fault_read_as_usage_limit(text):
    print("PROOF_REACHED", flush=True)
    assert bare.limit_hit(text, "") is False


@pytest.mark.parametrize("text", [
    "5-hour limit reached ∙ resets 3pm", "Weekly limit reached", "Claude usage limit reached",
    "You exceeded your current quota", "Quota exceeded for requests per minute", "insufficient_quota",
])
def test_usage_limits_are_still_recognised(text):
    assert bare.limit_hit(text, "") is True


# C108: the provider switch passes but the region, credential and proxy names do not; the user is told how to pass them.
def test_reveals_bug_dropped_provider_names_get_no_hint(monkeypatch, capsys):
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
    print("PROOF_REACHED", flush=True)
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


# C109: a full model ID with a digit-first family, a -latest tail, or a Bedrock or Vertex form is a model ID.
@pytest.mark.parametrize("name", [
    "claude-3-5-haiku-20241022", "claude-3-7-sonnet-20250219", "claude-3-5-sonnet-latest",
    "us.anthropic.claude-sonnet-4-20250514-v1:0", "claude-sonnet-4@20250514",
])
def test_reveals_bug_full_model_id_refused(name):
    print("PROOF_REACHED", flush=True)
    assert bare.check_model(name) == name


@pytest.mark.parametrize("name", ["", "gpt-5", "best", "opusplan", "sonnet[1m]", "claude-", "claude", "-claude-opus-5",
                                  "claude-opus-5 --dangerously-skip-permissions", "claude-opus-5\n"])
def test_other_names_are_still_refused(name):
    with pytest.raises(ValueError):
        bare.check_model(name)


# C110: an event line is cut only at LF; JSON may carry these characters raw inside a string.
# Not VT, FF or a bare CR: strict JSON refuses a raw control character, so such a line never parsed either way.
@pytest.mark.parametrize("char", ["\u2028", "\u2029", "\x85"])
def test_reveals_bug_limit_event_cut_at_a_line_separator(char):
    event = json.dumps({"type": "result", "is_error": True, "result": "Claude usage limit reached%sresets 3pm" % "@@"})
    stream = '{"type": "system", "subtype": "init"}\n' + event.replace("@@", char) + "\n"
    print("PROOF_REACHED", flush=True)
    assert bare.limit_hit("", stream) is True


def test_crlf_stream_is_still_read():
    stream = '{"type": "system"}\r\n{"type": "result", "is_error": true, "result": "usage limit reached"}\r\n'
    assert bare.limit_hit("", stream) is True


# C111: an answer whose outer bracket fails to parse gives nothing, not the object nested inside it.
@pytest.mark.parametrize("text", [
    '{"verdict": "fail", "detail": {"ok": true}, "summ',
    '{"verdict": "fail",, "detail": {"ok": true}}',
    'Answer: {"verdict": "fail" "detail": {"ok": true}} done',
    '[{"ok": true}, {"verdict": ]',
    '{"note": "a } in a string", "detail": {"ok": true},}',
])
def test_reveals_bug_fragment_of_a_broken_answer_is_returned(text):
    print("PROOF_REACHED", flush=True)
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


# C112: a stop signal between Popen and the registration must not leave a running worker that no list holds.
def test_reveals_bug_worker_outlives_an_interrupted_start(monkeypatch, tmp_path):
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
        print("PROOF_REACHED", flush=True)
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


# C113: without a job object, what a worker that ended by itself left running is still stopped by close().
@pytest.mark.skipif(bare.os.name != "nt", reason="the taskkill fallback is Windows only")
def test_reveals_bug_leftover_of_a_finished_worker_survives_close(monkeypatch, tmp_path):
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
        print("PROOF_REACHED", flush=True)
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


# Second round. C111: a bracket in the prose around a good answer is not the answer's own outer bracket.
@pytest.mark.parametrize("text, want", [
    ('{"verdict": "pass"}\nNote: x lies in [0, 1) only.', {"verdict": "pass"}),
    ('Note: x lies in [0, 1) only.\n{"verdict": "pass"}', {"verdict": "pass"}),
    ('I used the pattern [^"]+ to match. {"verdict": "pass"}', {"verdict": "pass"}),
    ('[5" pipe] {"a": 1}', {"a": 1}),
    ('{"a": 1} then fill in {name', {"a": 1}),
    ('Open [{DIR] first. {"a": 1}', {"a": 1}),
])
def test_reveals_bug_prose_bracket_loses_a_good_answer(text, want):
    form, found, start, end = bare.find_answer_object(text)
    print("PROOF_REACHED", flush=True)
    assert (form, found) == ("embedded", want) and json.loads(text[start:end]) == want


# C111: paired quotes around a stray closer end the skip early; the object nested after it is still not the answer.
def test_reveals_bug_stray_quoted_closer_hands_back_a_nested_object():
    text = '{"a": 1,, "note": "type "}" to close", "detail": {"ok": true}}'
    print("PROOF_REACHED", flush=True)
    assert bare.find_answer_object(text) == (None, None, -1, -1)


@pytest.mark.parametrize("text", ['{"detail" {"ok": true}}', '{"a": "cut off {"ok": true}', '[1, {"ok": true}, 2 3]'])
def test_broken_answer_with_a_key_read_still_gives_nothing(text):
    assert bare.find_answer_object(text) == (None, None, -1, -1)


def test_a_broken_draft_before_a_whole_answer_is_skipped():
    assert bare.find_answer_object('Draft: {"a": 1,} Final: {"a": 2}')[:2] == ("embedded", {"a": 2})


# C107: the browser's whole message, not only its name, is a storage fault.
@pytest.mark.parametrize("text", [
    "DOMException [QuotaExceededError]: The quota has been exceeded.",
    "Uncaught QuotaExceededError: Failed to execute 'setItem' on 'Storage': Setting the value of 'k' exceeded the quota.",
])
def test_reveals_bug_browser_storage_message_read_as_usage_limit(text):
    print("PROOF_REACHED", flush=True)
    assert bare.limit_hit(text, "") is False


def test_a_usage_limit_on_another_line_than_a_storage_fault_still_counts():
    assert bare.limit_hit("QuotaExceededError: The quota has been exceeded.\nYou exceeded your current quota", "") is True
    assert bare.limit_hit("QuotaExceededError in cache; rate limit hit", "") is True


# C112: the worker stopped after an interrupted start must not keep its pipes open in the launcher.
def test_reveals_bug_interrupted_start_leaves_the_pipes_open(monkeypatch, tmp_path):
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
        print("PROOF_REACHED", flush=True)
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


# C113: the process snapshot is closed, or never made, when the worker's creation time cannot be read.
def test_reveals_bug_snapshot_handle_leaks_when_the_worker_cannot_be_read(monkeypatch):
    fake = FakeKernel32()
    monkeypatch.setattr(bare.ctypes, "WinDLL", lambda *args, **kwargs: fake, raising=False)

    class Proc:
        pid, _handle = 4, 8

    found = bare._windows_leftovers(Proc())
    print("PROOF_REACHED", flush=True)
    assert found == [] and fake.closed == fake.opened
