"""The parts every bare-agents launcher shares: the worker environment, the model check, the limit pattern and
where it may look, the token count, stopping a worker's whole process tree, the load-check probe and where an answer's
JSON object is. Imported by run_oneshot.py and run_tool_worker.py; not run by itself."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

MODELS = ("haiku", "sonnet", "opus", "fable")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
MAX_JOBS = 16   # one laptop did best at 15 to 16 slim agents at once, and worse at 20
ONESHOT_PROBE_USD = 0.05
CONFIRM_ABOVE = 10
# 429 counts only as a number of its own, not inside a token count, a process id or a request id, and not as a line
# number, a duration or a size. A disk quota (macOS writes "Disc"), Windows error 1816 "Not enough quota", a line
# with a browser's QuotaExceededError, a file size or memory limit and an overloaded function are not usage limits.
LIMIT_PATTERN = re.compile(r"usage limit|rate limit|rate_limit|ratelimiterror|too ?many ?requests|"
                           r"(?<![a-z0-9])(?<!\d[.,])(?<!line )(?<!\.py:)(?<!\.js:)(?<!\.ts:)(?<!\.go:)(?<!\.c:)429(?![a-z0-9]|:\d|: (?:error|warning|note)\b|[.,]\d| (?:ms|s|seconds?|bytes?|lines?)\b)|"
                           r"overloaded(?! (?:function|method|operator))|(?<!size )(?<!memory )(?<!depth )(?<!files )(?<!recursion )limit reached|"
                           r"(?m:^(?!.*quotaexceedederror).*?(?<!dis[kc] )(?<!not enough )quota)|hit your (?:\S+ )?limit", re.I)

# Environment passed to workers: only what claude needs to run and sign in (Windows and POSIX), plus
# ANTHROPIC_* settings. --pass-env NAME adds more names. Secrets such as GH_TOKEN stay out of the worker.
# CLAUDE_* is named one by one, because a session puts its own token, socket and ids there.
ENV_ALLOW = ("PATH", "SYSTEMROOT", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "COMSPEC", "PATHEXT",
             "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
             "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_GIT_BASH_PATH",
             # Windows facts about the machine, no secrets. Without them a tool in the worker expands
             # %SystemDrive% or %ProgramData% to the literal text and writes into a folder of that name.
             "SYSTEMDRIVE", "WINDIR", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432",
             "COMMONPROGRAMFILES", "COMMONPROGRAMFILES(X86)", "USERNAME", "USERDOMAIN", "HOMEDRIVE", "HOMEPATH",
             "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
             # The same facts on POSIX, no secrets. Without them $TMPDIR and $USER expand to nothing in a worker's
             # commands, temp files go to the shared /tmp, and its tools run in the C locale.
             "TMPDIR", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_COLLATE", "LC_MESSAGES",
             "LC_NUMERIC", "LC_TIME", "LC_MONETARY")
ENV_PREFIXES = ("ANTHROPIC_",)
# The session's own variables: --pass-env does not add these. Without CLAUDECODE a worker does not think it is nested.
ENV_NEVER = re.compile(r"CLAUDECODE|CLAUDE_PID|CLAUDE_.*(MESSAGING|SESSION).*")
# What claude also reads to reach its provider. These hold or lead to secrets, so they pass only by --pass-env;
# a worker that cannot sign in or connect without them is why the user is told their names.
ENV_HINT = {"CLAUDE_CODE_USE_BEDROCK": re.compile(r"AWS_.+"),
            "CLAUDE_CODE_USE_VERTEX": re.compile(r"CLOUD_ML_REGION|GOOGLE_APPLICATION_CREDENTIALS|GOOGLE_CLOUD_PROJECT"),
            None: re.compile(r"HTTPS?_PROXY|NO_PROXY|NODE_EXTRA_CA_CERTS")}   # None: with any provider


def worker_env(extra: list[str] | None = None) -> dict[str, str]:
    """The allow-listed part of os.environ, plus the names in extra (from --pass-env)."""
    wanted = {n.upper() for n in ENV_ALLOW} | {n.upper() for n in extra or []}
    env = {k: v for k, v in os.environ.items()
           if not ENV_NEVER.fullmatch(k.upper()) and (k.upper() in wanted or k.upper().startswith(ENV_PREFIXES))}
    env["BARE_AGENTS_WORKER"] = "1"   # lets a guard hook tell a worker from the user's own chat
    kept = {k.upper() for k in env}
    switches = [s for s in ENV_HINT if s is None or (os.environ.get(s) or "0").lower() not in ("0", "false", "no", "off")]
    held = sorted({k.upper() for k in os.environ if any(ENV_HINT[s].fullmatch(k.upper()) for s in switches)} - kept)
    if held:   # names only: the values are secrets
        warn_once(f"not passed to workers: {', '.join(held)}. If workers cannot sign in or connect, "
                  f"add --pass-env NAME for each")
    return env


def check_model(name: str) -> str:
    """Accept one of the four model families, or a full claude-* model ID, also in its Bedrock form
    (us.anthropic.claude-...-v1:0) or Vertex form (claude-...@date)."""
    if name in MODELS or re.fullmatch(r"(?:[a-z0-9-]+\.)*claude(?:-[a-z0-9]+)+(?:[@:][a-z0-9.:-]+)?", name or "", re.ASCII):
        return name
    raise ValueError(f"choose a worker model: one of {', '.join(MODELS)}, or a full claude-* model ID (got {name!r})")


def load_tokens(outer: dict) -> int:
    """Every input token a reply counts, cached ones included: Claude Code reports most of a start load as cache.
    0 when usage is missing or any of its counts cannot be read."""
    usage = outer.get("usage")
    if not isinstance(usage, dict):
        return 0
    try:
        return sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    except (TypeError, ValueError, OverflowError):   # part of a count would pass for a smaller load
        return 0


def error_text(stdout: str) -> str:
    """The text the CLI's own error channels put in json or stream-json output: an error result's text, and the
    error fields of an assistant API-error event (with that event's message). Never a successful answer, never raw
    stream bytes such as ids or token counts, and never a system retry notice: a run that retried a 429 and
    recovered did not hit a limit. An object of type "error" counts only when it is the whole output, because then
    no retry came after it."""
    parts = []
    kinds = (None, "result", "assistant")
    lines = (stdout or "").split("\n")   # LF only: JSON may carry U+2028, U+2029 or U+0085 raw inside a string
    try:
        whole = json.loads(stdout or "")
    except (ValueError, RecursionError):
        whole = None
    if isinstance(whole, dict):                 # one object, possibly printed over several lines
        lines = [json.dumps(whole)]
        kinds += ("error",)
    for line in lines:
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict) or event.get("type") not in kinds:
            continue
        if event.get("type") in (None, "result") and event.get("is_error") and isinstance(event.get("result"), str):
            parts.append(event["result"])
        for key in ("error", "error_status"):
            if isinstance(event.get(key), (str, int, dict)) and not isinstance(event.get(key), bool):
                parts.append(json.dumps(event[key]) if isinstance(event[key], dict) else str(event[key]))
        message = event.get("message")
        if event.get("error") and isinstance(message, dict) and isinstance(message.get("content"), list):
            parts += [c["text"] for c in message["content"] if isinstance(c, dict) and isinstance(c.get("text"), str)]
    return "\n".join(parts)


def limit_hit(stderr: str | None, stdout: str | None) -> bool:
    """A usage limit, read only from stderr and the CLI's error channels in stdout."""
    return bool(LIMIT_PATTERN.search(stderr or "") or LIMIT_PATTERN.search(error_text(stdout or "")))


JSON_FENCE = re.compile(r"```(?:json)?[ \t]*\r?\n(.*)\n```", re.DOTALL | re.IGNORECASE)


KEY_READ = re.compile(r'\{\s*"(?:[^"\\]|\\.)*"')   # an object that got as far as its first key


def _bracket_end(raw: str, i: int) -> int:
    """The index after the bracket that closes the one opened at i, strings skipped; -1 if it never closes."""
    depth, quoted = 0, False
    while i < len(raw):
        c = raw[i]
        if quoted:
            i += c == "\\"   # the escaped character is skipped with it
            quoted = c != '"'
        elif c == '"':
            quoted = True
        elif c in "{[":
            depth += 1
        elif c in "}]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def find_answer_object(text: str) -> tuple[str | None, dict | None, int, int]:
    """Where an answer's one JSON object is: (form, object, start, end) with form "whole" (the whole text), "fence"
    (one closed code fence around all of it) or "embedded" (exactly one top-level object with only prose around it).
    Zero objects, two or more, a top-level array holding objects, or an object inside a bracket that read a key and
    then is cut off or does not parse give (None, None, -1, -1). Decides nothing:
    callers keep their own strict rules and say when they used anything but the whole text."""
    none = (None, None, -1, -1)
    s = (text or "").strip()
    decoder = json.JSONDecoder()
    fence = JSON_FENCE.fullmatch(s) if s.startswith("```") else None
    for form, body in (("whole", s), ("fence", fence.group(1) if fence else None)):
        if not body:
            continue
        try:
            value = json.loads(body)
        except (ValueError, RecursionError):
            continue
        if not isinstance(value, dict):
            return none
        start = (text or "").find(body)
        return form, value, start, start + len(body)
    found, i, raw = [], 0, text or ""
    while True:
        i = min((p for p in (raw.find("{", i), raw.find("[", i)) if p >= 0), default=-1)
        if i < 0:
            break
        try:
            value, end = decoder.raw_decode(raw, i)
        except (ValueError, RecursionError) as exc:
            # A bracket that failed before any key was read is prose, such as [0, 1) or a quoted pattern [^"]+:
            # step past the one character. Quotes mean nothing there, so nothing is skipped by them.
            pos = getattr(exc, "pos", None)
            if pos is not None and not KEY_READ.search(raw, i, pos):
                i += 1
                continue
            # A key was read, so this is a broken answer. Never step inside: what is nested in it is not the answer.
            i = _bracket_end(raw, i)
            if i < 0:   # cut off before it closed
                return none
            depth = 0
            for c in raw[i:]:   # a closer too many: a quote in the broken answer ended the skip early
                depth += (c in "{[") - (c in "}]")
                if depth < 0:
                    return none
            continue
        if isinstance(value, dict) or any(isinstance(v, (dict, list)) for v in value):
            found.append((value, i, end))   # a list of plain values, such as [1], is prose
        i = end
    if len(found) != 1 or not isinstance(found[0][0], dict):
        return none
    value, start, end = found[0]
    return "embedded", value, start, end


class _JobLimits(ctypes.Structure):   # JOBOBJECT_BASIC_LIMIT_INFORMATION
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32), ("SchedulingClass", ctypes.c_uint32)]


class _JobExtendedLimits(ctypes.Structure):   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("BasicLimitInformation", _JobLimits), ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_kernel32 = None
_WARNED: set[str] = set()   # stderr warnings already given once


def warn_once(text: str) -> None:
    if text not in _WARNED:
        _WARNED.add(text)
        print(f"{Path(sys.argv[0]).stem}: {text}", file=sys.stderr)   # the launcher that runs


def _windows_job(pid: int):
    """A job object that holds this process, and every process it starts, and kills them all when its last handle
    closes: when the worker ends, when it is stopped, or when the launcher dies, even killed hard. None if it
    cannot be made (the caller falls back to taskkill /T).

    The process already runs when it is put in the job, so a child it starts in that short moment stays outside."""
    global _kernel32
    from ctypes import wintypes
    try:
        if _kernel32 is None:
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateJobObjectW.restype = wintypes.HANDLE
            k.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
            k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
            k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
            k.CloseHandle.argtypes = (wintypes.HANDLE,)
            _kernel32 = k
        k = _kernel32
        job = k.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            info = _JobExtendedLimits()
            info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):   # extended limits
                raise ctypes.WinError(ctypes.get_last_error())
            # The launcher still holds the process (Popen keeps its handle), so this pid cannot belong to another.
            handle = k.OpenProcess(0x0001 | 0x0100, False, pid)   # PROCESS_TERMINATE | PROCESS_SET_QUOTA
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not k.AssignProcessToJobObject(job, handle):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                k.CloseHandle(handle)
        except OSError:
            k.CloseHandle(job)
            raise
        return job
    except (OSError, AttributeError) as exc:
        warn_once(f"could not put a worker in a Windows job object ({exc}); stopping worker trees with taskkill /T instead")
        return None


class _ProcessEntry(ctypes.Structure):   # PROCESSENTRY32W
    _fields_ = [("dwSize", ctypes.c_uint32), ("cntUsage", ctypes.c_uint32), ("th32ProcessID", ctypes.c_uint32),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", ctypes.c_uint32), ("cntThreads", ctypes.c_uint32),
                ("th32ParentProcessID", ctypes.c_uint32), ("pcPriClassBase", ctypes.c_long), ("dwFlags", ctypes.c_uint32),
                ("szExeFile", ctypes.c_wchar * 260)]


def _windows_leftovers(proc) -> list[tuple[int, int]]:
    """Without a job object: (pid, open handle) of each live process this worker started itself. The caller closes
    the handles; while one is open its pid is not given out again.

    Popen still holds the worker, so the worker's pid is its own: a process that names it as parent and is not
    older than it is its child. A process whose own parent has also ended is not found."""
    from ctypes import wintypes
    found: list[tuple[int, int]] = []
    try:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.restype = k.OpenProcess.restype = wintypes.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(ctypes.c_uint64),) * 4
        k.CloseHandle.argtypes = (wintypes.HANDLE,)

        def born(handle: int) -> int | None:
            times = [ctypes.c_uint64() for _ in range(4)]
            return times[0].value if k.GetProcessTimes(handle, *map(ctypes.byref, times)) else None

        worker = born(int(proc._handle))
        if worker is None:
            return found
        snap = k.CreateToolhelp32Snapshot(2, 0)   # TH32CS_SNAPPROCESS
        if not snap or snap == ctypes.c_void_p(-1).value:
            return found
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(entry)
            more = k.Process32FirstW(snap, ctypes.byref(entry))
            while more:
                if entry.th32ParentProcessID == proc.pid and entry.th32ProcessID != proc.pid:
                    handle = k.OpenProcess(0x1000, False, entry.th32ProcessID)   # PROCESS_QUERY_LIMITED_INFORMATION
                    if handle and (born(handle) or 0) >= worker:
                        found.append((entry.th32ProcessID, handle))
                    elif handle:   # older than the worker: the child of an earlier owner of the pid
                        k.CloseHandle(handle)
                more = k.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k.CloseHandle(snap)
    except (OSError, AttributeError, TypeError, ValueError):   # no such call, or not a real Popen
        pass
    return found


LIVE_TREES: set = set()   # WorkerTree objects whose worker has not ended
_LIVE_LOCK = threading.Lock()
DRAIN_SECONDS = 10   # after a stop, the longest wait for the last output
LEFTOVER_GRACE = 0.5   # after the worker itself ended, the wait for its pipes to close before its leftovers are stopped
STOPPING = threading.Event()   # set by kill_all_trees: a worker that starts after it is stopped at once


class WorkerTree:
    """One worker process and every process it starts, so the whole tree can be stopped at once.

    Windows: the worker goes into its own kill-on-close job object. POSIX: it leads its own session, and its
    process group is killed. A timed-out agent's scripts kept running for hours without this."""

    def __init__(self, args: list[str], cwd: Path, env: dict, stderr: int = subprocess.PIPE):
        extra = {} if os.name == "nt" else {"start_new_session": True}
        self.lock = threading.Lock()
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr, text=True, encoding="utf-8",
                                     errors="replace", cwd=cwd, env=env, **extra)
        self.job = None
        try:
            self.job = _windows_job(self.proc.pid) if os.name == "nt" else None
            self.proc.stdin.reconfigure(newline="")   # Windows would write each \n of the prompt as \r\n
            with _LIVE_LOCK:
                LIVE_TREES.add(self)
        except BaseException:   # a stop signal here would leave a running worker that no list holds
            self.kill()
            self.close()
            for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                with contextlib.suppress(OSError, ValueError):
                    pipe and pipe.close()
            raise
        if STOPPING.is_set():   # the launcher began stopping while this worker was being started
            self.kill()

    def kill(self) -> None:
        """Stop the worker and everything it started."""
        with self.lock:
            if os.name != "nt":
                self._killpg()
            elif self.job:
                _kernel32.TerminateJobObject(self.job, 1)
            elif self.proc.poll() is None:
                # The worker still runs, so its pid is its own; taskkill walks its children from it.
                try:
                    subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True, timeout=15)
                except (OSError, subprocess.TimeoutExpired) as exc:   # the worker itself is still stopped below
                    warn_once(f"taskkill failed ({exc}); processes a worker started may still be running")
            try:
                self.proc.kill()
            except OSError:
                pass

    def close(self) -> None:
        """After the worker ended: stop anything it left running and let go of the tree."""
        with self.lock:
            if os.name != "nt":
                self._killpg()
            elif self.job:
                _kernel32.CloseHandle(self.job)   # kill on close: whatever the worker left behind stops here
                self.job = None
            else:   # no job: taskkill cannot walk from a worker that ended, so start at the children it left
                for pid, handle in _windows_leftovers(getattr(self, "proc", None)):
                    try:
                        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        warn_once(f"taskkill failed ({exc}); processes a worker started may still be running")
                    finally:
                        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
        with _LIVE_LOCK:   # only now: a signal that breaks in above still finds the tree in kill_all_trees
            LIVE_TREES.discard(self)

    def _killpg(self) -> None:
        try:
            if self.proc.returncode is not None:   # collected: its pid is free unless its group still has members
                try:
                    os.kill(self.proc.pid, 0)
                except ProcessLookupError:   # no new process has the pid, so a group of that number is what the worker left
                    pass
                else:   # the pid was given out again, which happens only once the worker's group is empty
                    return
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


class _SignalExit(SystemExit):
    """The exit a stop signal asks for, told apart from a launcher's own sys.exit."""


def _exit_on_signal(signum, frame):
    raise _SignalExit(128 + signum)


def kill_all_trees() -> None:
    """Stop every live worker tree (the launcher was interrupted or is exiting).

    A helper thread does it: a repeated signal or Ctrl+C raises only in the main thread, so it cannot leave trees
    running. What it raised is raised again once the trees are stopped."""
    done = threading.Event()
    failed: list[Exception] = []
    late: BaseException | None = None

    def stop() -> None:
        try:
            STOPPING.set()
            with _LIVE_LOCK:
                trees = list(LIVE_TREES)
            for tree in trees:
                try:
                    tree.kill()
                except Exception as exc:   # the other trees must still be stopped
                    failed.append(exc)
        except Exception as exc:   # raised again below, by the caller's own thread
            failed.append(exc)
        finally:
            done.set()

    while not done.is_set():   # an interrupted start may not have started anything; stopping a tree twice is harmless
        try:
            threading.Thread(target=stop).start()
            done.wait()
        except RuntimeError:   # no new thread can start, for example while Python shuts down
            stop()
        except BaseException as exc:
            late = exc
    if late is not None:
        raise late
    if failed:
        raise failed[0]


def _start_tree(args: list[str], cwd: Path | None, env: dict) -> WorkerTree:
    """Start a worker from a helper thread while this one only waits. A stop signal or Ctrl+C raises only in the
    main thread, so it cannot break out of Popen and leave a started worker that LIVE_TREES does not hold.
    What it raised is raised again once the worker is registered and stopped."""
    made: dict = {}
    ready = threading.Event()
    once = threading.Lock()
    late: BaseException | None = None

    def start() -> None:
        if not once.acquire(blocking=False):   # an earlier attempt already starts the worker
            return
        try:
            made["tree"] = WorkerTree(args, cwd, env)
        except BaseException as exc:   # raised again below, by the caller's own thread
            made["failed"] = exc
        finally:
            ready.set()

    while not ready.is_set():   # an interrupted start may not have started anything; the worker starts only once
        try:
            try:
                threading.Thread(target=start).start()
            except RuntimeError:   # no new thread can start, for example while Python shuts down
                start()
            ready.wait()
        except BaseException as exc:
            late = exc
    tree = made.get("tree")
    if late is not None:
        if tree is not None:
            tree.kill()
            tree.close()
        raise late
    if tree is None:
        raise made["failed"]
    return tree


def run_tree(args: list[str], *, cwd: Path | None, env: dict, timeout: float, input: str = "") -> subprocess.CompletedProcess:
    """Like subprocess.run(capture_output=True, text=True), but a timeout or an interrupt stops the worker's whole
    process tree, and whatever the worker left running is stopped when it ends. Exception: on Windows without a job
    object (see _windows_job), only the processes that worker started itself, and what still hangs under them, are found.

    A helper thread talks to the worker and this one only waits, in short steps. On Windows communicate() itself
    blocks past its timeout while a worker does not read a large prompt, and it holds back Ctrl+C."""
    tree = _start_tree(args, cwd, env)
    talk: dict = {}
    done = threading.Event()

    def exchange() -> None:
        try:
            talk["out"], talk["err"] = tree.proc.communicate(input)
        except Exception as exc:   # raised again below, by the caller's own thread
            talk["failed"] = exc
        finally:
            done.set()

    try:
        threading.Thread(target=exchange, daemon=True).start()
        end = time.monotonic() + timeout
        gone = None   # when the worker itself was first seen ended while its pipes were still open
        while not done.wait(max(0.0, min(0.1, end - time.monotonic()))):
            if time.monotonic() >= end:
                tree.kill()
                done.wait(DRAIN_SECONDS)   # what the worker wrote before it was stopped
                raise subprocess.TimeoutExpired(args, timeout, output=talk.get("out"), stderr=talk.get("err"))
            if gone is None and tree.proc.poll() is not None:
                gone = time.monotonic()
            if gone is not None and time.monotonic() - gone >= LEFTOVER_GRACE:
                tree.kill()   # something the worker started holds its pipes open; the worker's own exit code is kept
                gone = float("inf")   # once is enough; if the pipes still stay open, the timeout applies as before
        if "failed" in talk:
            raise talk["failed"]
        return subprocess.CompletedProcess(args, tree.proc.returncode, talk["out"], talk["err"])
    except BaseException:
        tree.kill()
        raise
    finally:
        tree.close()


@contextlib.contextmanager
def exit_on_signals():
    """POSIX: each worker leads its own session, so a hang-up, a plain `kill` or a quit (Ctrl+\\) of the launcher
    does not reach it. Inside this block those signals become a normal exit, which stops the workers on the way out.
    A signal already ignored stays ignored: `nohup` does that so a batch outlives its terminal."""
    old = {}
    if os.name != "nt" and threading.current_thread() is threading.main_thread():
        for sig in [getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGQUIT") if hasattr(signal, name)]:
            if signal.getsignal(sig) is signal.SIG_IGN:
                continue
            old[sig] = signal.signal(sig, _exit_on_signal)
    try:
        yield
    except (_SignalExit, KeyboardInterrupt):
        kill_all_trees()   # before the old handlers return: with those a repeat could end the launcher at once
        raise
    finally:
        for sig, handler in old.items():
            signal.signal(sig, handler)


def _json_object(stdout: str) -> dict | None:
    try:
        outer = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    return outer if isinstance(outer, dict) else None


def probe(cmd: list[str], *, env: dict, timeout: float, cwd: Path | None = None, stdin: str = "Reply OK",
          read: Callable[[str], dict | None] = _json_object) -> dict:
    """Start one worker exactly as the real ones start, asked only to reply. Its input tokens are the load every
    worker carries before its task. Returns {input_tokens, cost_usd}, or {error, limit_hit} when it failed.
    read turns stdout into the final result object (None when there is none)."""
    try:
        with exit_on_signals():
            proc = run_tree(cmd, input=stdin, timeout=timeout, cwd=cwd, env=env)
    except subprocess.TimeoutExpired as exc:
        return {"error": f"probe worker failed: {exc}", "limit_hit": limit_hit(exc.stderr, exc.output)}
    except OSError as exc:   # the worker could not be started: no such command, or no such cwd
        return {"error": f"probe worker failed: {exc}", "limit_hit": False}
    outer = read(proc.stdout or "")
    if outer is None:
        detail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[:300]
        return {"error": f"probe worker failed (exit {proc.returncode}): {detail}",
                "limit_hit": limit_hit(proc.stderr, proc.stdout)}
    if outer.get("is_error") or outer.get("subtype", "success") != "success":
        detail = str(outer.get("result") or outer.get("subtype"))[:300]
        return {"error": f"probe worker ended with an error: {detail}", "limit_hit": limit_hit(proc.stderr, proc.stdout),
                "cost_usd": outer.get("total_cost_usd")}
    tokens = load_tokens(outer)
    if outer.get("type") not in (None, "result") or tokens <= 0:   # every real reply counts input tokens
        detail = ((proc.stderr or "").strip() or (proc.stdout or "").strip())[:300]
        return {"error": f"probe worker gave no result with a token count (exit {proc.returncode}): {detail}",
                "limit_hit": limit_hit(proc.stderr, proc.stdout), "cost_usd": outer.get("total_cost_usd")}
    return {"input_tokens": tokens, "cost_usd": outer.get("total_cost_usd")}


@contextlib.contextmanager
def only_run(out):
    """Hold an output folder for one run: True, or False when another run has it. The system drops the lock when the
    process dies, so a crash never blocks the next run. run.lock itself stays and means nothing on its own."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "run.lock", "a", encoding="utf-8") as f:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            yield False
            return
        try:
            yield True
        finally:
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
