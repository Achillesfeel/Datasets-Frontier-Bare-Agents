#!/usr/bin/env python3
"""Run doers: bare headless Claude agents with the tools (and optionally skills) you name, one per folder.

Each doer runs in its own folder with the user's PreToolUse guard hooks, permission checks on, and its whole
process tree stopped on timeout or exit. One launch can run a wide wave (--key-file, --per-key, --control).

Usage:
  run_tool_worker.py --prompt-file task.md --dirs work/*/ --model sonnet --effort medium
      --tools Bash,Read,Write --budget-usd 3 --jobs 6 --confirm-count 19 --out live.jsonl

Flags, outputs and exit codes: references/commands.md
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import ctypes
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bare  # noqa: E402
from bare import CONFIRM_ABOVE, EFFORTS, LIMIT_PATTERN, MAX_JOBS, MODELS, check_model, load_tokens  # noqa: E402,F401

from run_oneshot import incomplete, receipt  # noqa: E402

SYSTEM_PROMPT = ("You are a bare worker in a throwaway folder. Do the task in the user message "
                 "inside the current folder only, then stop with a short report.")
# Added when --skill names skills. The skills that ask before they start go on in a headless run
# only when the task names them, and a worker cannot see the launcher's options.
NAMED_SKILLS = (" The task names these skills: {names}. Start any of them that fits without asking first; "
                "every other question or limit in a skill still holds.")
PASS_ENV: list[str] = []   # from --pass-env


def worker_env(extra: list[str] | None = None) -> dict[str, str]:
    return bare.worker_env(PASS_ENV if extra is None else extra)


MAX_OVERHEAD = 12000
MAX_OVERHEAD_SKILLS = 15000   # skills on: Claude Code's own skill list alone is about 6,000 tokens
MAX_PULSE = 3600   # a very long wait overflows and would end the pulse
CONTROL_EVERY = 1.0   # seconds between two reads of the --control file


def tool_list(tools: str, skills: bool) -> list[str]:
    names = [t.strip() for t in tools.split(",") if t.strip()]
    if not names:
        raise ValueError("--tools must name at least one tool; for a tool-less agent use run_oneshot.py")
    if skills and "Skill" not in names:
        names.insert(0, "Skill")
    return names


def guard_hooks(settings_path: Path | None = None) -> list:
    """The PreToolUse hook groups in the user's settings (the guards); [] when there are none or the file is unreadable."""
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    path = settings_path or (Path(config) if config else Path.home() / ".claude") / "settings.json"
    try:
        hooks = (json.loads(path.read_text(encoding="utf-8")).get("hooks") or {}).get("PreToolUse") or []
    except (OSError, ValueError, AttributeError):
        return []
    return hooks if isinstance(hooks, list) else []


def ancestor_excludes(folders: list[Path]) -> list[str]:
    """Exact ancestor paths, computed without opening or inspecting any instruction files."""
    names = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
    parents = {parent for folder in folders for parent in folder.parents}
    return sorted((parent / name).as_posix() for parent in parents for name in names)


def parent_memory_files(folders: list[Path]) -> list[str]:
    """The memory files that exist above the worker folders, never one inside a worker folder. Checked, never read."""
    names = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
    roots = {Path(folder).resolve() for folder in folders}
    parents = {parent for root in roots for parent in root.parents}
    found = {parent / name for parent in parents for name in names if os.path.isfile(parent / name)}
    return sorted(path.as_posix() for path in found if not roots.intersection(path.parents))


def write_guard_settings(hooks: list, excludes: list[str] | None = None) -> Path | None:
    """Pass guards unchanged and scope parent exclusions to this launch only."""
    settings = {}
    if hooks:
        settings["hooks"] = {"PreToolUse": hooks}
    if excludes:
        settings["claudeMdExcludes"] = excludes
    if not settings:
        return None
    fd, name = tempfile.mkstemp(prefix="bare-agents-guards-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(settings, f)
    return Path(name)


def write_worker_settings(hooks: list, excludes: list[str] | None) -> Path | None:
    """The settings file for this launch's workers: the guards unchanged, plus the memory files to leave out."""
    return write_guard_settings(hooks, excludes)


def worker_cmd(model: str, tools: list[str], skills: bool, budget: float, max_turns: int,
               effort: str | None = None, guards: Path | None = None, named: list[str] | None = None) -> list[str]:
    joined = ",".join(tools)
    system = SYSTEM_PROMPT + (NAMED_SKILLS.format(names=", ".join(named)) if named else "")
    # Windows cannot start an installed claude.cmd shim by its bare name, so that one needs its full path.
    found = shutil.which("claude")
    cmd = [
        found if found and found.lower().endswith(".cmd") else "claude", "-p",
        "--system-prompt", system,
        "--tools", joined,
        "--allowedTools", joined,
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--setting-sources", "project" if skills else "",
        "--model", model,
        "--max-turns", str(max_turns),
        "--max-budget-usd", str(budget),
        "--output-format", "stream-json", "--verbose",
    ]
    if not skills:
        cmd.append("--disable-slash-commands")
    if effort:
        cmd += ["--effort", effort]
    if guards:
        cmd += ["--settings", str(guards)]
    return cmd


def probe(cmd: list[str], folder: Path, timeout: int) -> dict:
    """One worker started as the real ones are (but one turn), asked only to reply."""
    pcmd = list(cmd)
    pcmd[pcmd.index("--max-turns") + 1] = "1"
    pcmd[pcmd.index("--output-format") + 1] = "json"
    if "--verbose" in pcmd:
        pcmd.remove("--verbose")
    ids = []

    def read(stdout):
        try:
            result = json.loads(stdout)
        except ValueError:
            return None
        if isinstance(result, dict):
            ids.extend(receipt(result, [])["model_ids"])
            return result
        return None

    check = bare.probe(pcmd, env=worker_env(), timeout=timeout, cwd=folder, read=read)
    if ids:
        check["model_ids"] = ids
    return check


def listed_skills(cmd: list[str], folder: Path, timeout: int = 120) -> list[str]:
    """The skills a worker started in this folder would list, read from Claude Code's start-up event.

    The process is stopped as soon as that event arrives, before any model call."""
    env = worker_env()
    pcmd = list(cmd)
    pcmd[pcmd.index("--output-format") + 1] = "stream-json"
    pcmd[pcmd.index("--max-turns") + 1] = "1"
    if "--verbose" not in pcmd:
        pcmd.append("--verbose")
    # The whole tree: behind a claude.cmd shim, the real process would outlive a plain kill and hold stdout open.
    tree = WorkerTree(pcmd + ["Reply OK"], folder, env, stderr=subprocess.DEVNULL)
    proc = tree.proc
    timer = threading.Timer(timeout, tree.kill)
    try:
        timer.start()
        proc.stdin.close()
        for line in proc.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "system" and event.get("subtype") == "init":
                return [str(s) for s in event.get("skills") or []]
    finally:
        timer.cancel()
        tree.kill()
        proc.stdout.close()
        proc.wait()
        tree.close()
    raise RuntimeError(f"could not read the skill list in {folder}")


def skills_to_hide(listed: list[str], keep: list[str]) -> list[str]:
    """Every listed skill that is not kept. Raises if a kept name is not listed (a typo would hide everything)."""
    missing = [k for k in keep if k not in listed]
    if missing:
        raise ValueError(f"--skill names not found in the folder: {', '.join(missing)} (listed: {', '.join(listed)})")
    return [s for s in listed if s not in keep]


def discover_hidden(cmd: list[str], folders: list[Path], keep: list[str], jobs: int) -> list[list[str]]:
    """Each folder's own skills to hide, in the order given, read at most 4 folders at a time.

    The first failure stops every folder not yet started; it is raised once the ones already started have ended.
    An interrupt stops the ones already started too."""
    stop = threading.Event()
    STOPPING.clear()

    def check(folder: Path) -> list[str]:
        if stop.is_set():
            return []   # never used: the failure that set stop is raised below
        try:
            return skills_to_hide(listed_skills(cmd, folder), keep)
        except BaseException:
            stop.set()
            raise

    # POSIX: each discovery leads its own session, so these signals must stop it from here, as in run_all.
    old_handlers = {}
    if os.name != "nt" and threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGHUP):
            old_handlers[sig] = signal.signal(sig, _exit_on_signal)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(jobs, len(folders), 4)) as pool:
            try:
                futures = [pool.submit(check, folder) for folder in folders]
                while concurrent.futures.wait(futures, timeout=0.1).not_done:   # short waits, so Ctrl+C gets through
                    pass
            except BaseException:   # leaving the pool waits for its threads, so stop what they run first
                stop.set()
                kill_all_trees()
                raise
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
    return [f.result() for f in futures]


def hide_skills(folder: Path, names: list[str]) -> None:
    """Switch the named skills off for this folder, keeping any other settings already there."""
    path = folder / ".claude" / "settings.json"
    data = {}
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
    overrides = dict(data.get("skillOverrides") or {})
    overrides.update({n: "off" for n in names})
    data["skillOverrides"] = overrides
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + chr(10), encoding="utf-8")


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
        print(f"run_tool_worker: {text}", file=sys.stderr)


def _windows_job(pid: int):
    """A job object that holds this process, and every process it starts, and kills them all when its last handle
    closes: when the worker ends, when it is stopped, or when the launcher dies, even killed hard. None if it
    cannot be made (the caller falls back to taskkill /T)."""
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


LIVE_TREES: set = set()   # WorkerTree objects whose worker has not ended
_LIVE_LOCK = threading.Lock()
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
        self.job = _windows_job(self.proc.pid) if os.name == "nt" else None
        with _LIVE_LOCK:
            LIVE_TREES.add(self)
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
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"], capture_output=True)
            try:
                self.proc.kill()
            except OSError:
                pass

    def close(self) -> None:
        """After the worker ended: stop anything it left running and let go of the tree."""
        with _LIVE_LOCK:
            LIVE_TREES.discard(self)
        with self.lock:
            if os.name != "nt":
                self._killpg()
            elif self.job:
                _kernel32.CloseHandle(self.job)   # kill on close: whatever the worker left behind stops here
                self.job = None

    def _killpg(self) -> None:
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _exit_on_signal(signum, frame):
    raise SystemExit(128 + signum)


def kill_all_trees() -> None:
    """Stop every live worker tree (the launcher was interrupted or is exiting)."""
    STOPPING.set()
    with _LIVE_LOCK:
        trees = list(LIVE_TREES)
    for tree in trees:
        tree.kill()


def run_tree(args: list[str], *, cwd: Path, env: dict, timeout: float, input: str = "") -> subprocess.CompletedProcess:
    """Like subprocess.run(capture_output=True, text=True), but a timeout stops the worker's whole process tree,
    and whatever the worker left running is stopped when it ends."""
    tree = WorkerTree(args, cwd, env)
    try:
        try:
            out, err = tree.proc.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired:
            tree.kill()
            tree.proc.communicate()
            raise subprocess.TimeoutExpired(args, timeout) from None
        return subprocess.CompletedProcess(args, tree.proc.returncode, out, err)
    finally:
        tree.close()


def folder_key(folder: Path, name: str) -> str:
    """The first line of <folder>/name, stripped; a folder without it (or with an empty first line) is its own key."""
    try:
        with (folder / name).open(encoding="utf-8-sig", errors="replace") as f:
            key = f.readline().strip()
    except OSError:
        key = ""
    return key or str(folder)


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")


CONTROL_RULES = {   # key: (test of a good value, what a good value is)
    "jobs": (lambda v: _number(v) and v == int(v) and 1 <= v <= MAX_JOBS, f"a whole number from 1 to {MAX_JOBS}"),
    "per_key": (lambda v: _number(v) and v == int(v) and v >= 1, "a whole number, 1 or more"),
    "stagger": (lambda v: _number(v) and 0 <= v <= MAX_PULSE, f"seconds, 0 or more and at most {MAX_PULSE}"),
    "pause": (lambda v: isinstance(v, bool), "true or false"),
}


def _shown(v) -> str:
    return json.dumps(v) if isinstance(v, bool) or v is None else f"{v:g}"


def read_control(path: Path, live: dict, has_keys: bool) -> None:
    """Apply the good values in the control file to live, printing one line for each change. A missing file, bad
    JSON or a bad value changes nothing and gets one stderr warning per distinct problem; the last good values stay."""
    keep = "; keeping the last good values"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        warn_once(f"control file {path}: not found{keep}")
        return
    except (OSError, ValueError) as exc:
        warn_once(f"control file {path}: not readable as JSON ({exc}){keep}")
        return
    if not isinstance(data, dict):
        warn_once(f"control file {path}: not a JSON object{keep}")
        return
    for key, value in data.items():
        if key not in CONTROL_RULES:
            warn_once(f"control file {path}: {key} is not a setting (jobs, per_key, stagger, pause); ignored")
            continue
        good, wanted = CONTROL_RULES[key]
        if not good(value):
            warn_once(f"control file {path}: {key} {json.dumps(value)} ignored: it must be {wanted}{keep}")
            continue
        if key == "per_key" and not has_keys:
            warn_once(f"control file {path}: per_key needs --key-file; ignored")
            continue
        if key in ("jobs", "per_key"):
            value = int(value)
        if live[key] != value:
            print(f"run_tool_worker: control: {key} {_shown(live[key])} -> {_shown(value)}", file=sys.stderr)
            live[key] = value


_REFUSAL = re.compile(
    r"permission(?:s)? (?:was |were )?(?:denied|refused)|requested permissions? to use|"
    r"not allowed to use|denied by (?:the )?user|blocked by (?:a )?PreToolUse", re.I)


_HOOK_REFUSAL = re.compile(r"\s*PreToolUse:([\w-]*)")   # how a tool result blocked by a guard hook begins


def project_folder_name(path: str) -> str:
    """The folder name Claude Code gives a working folder's transcripts."""
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def find_transcript(session_id, work: Path) -> Path | None:
    """This session's own transcript: in the working folder's project folder, else directly in another one."""
    if not isinstance(session_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    projects = (Path(config) if config else Path.home() / ".claude") / "projects"
    name = session_id + ".jsonl"
    own = projects / project_folder_name(str(Path(work).resolve())) / name
    if os.path.isfile(own):
        return own
    try:
        others = sorted(projects.iterdir())
    except OSError:
        return None
    return next((d / name for d in others if os.path.isfile(d / name)), None)


def result_text(content) -> str:
    """A tool result's text, whether it is a plain string or a list of blocks."""
    if isinstance(content, str):
        return content
    return "".join(b["text"] for b in content if isinstance(b, dict) and isinstance(b.get("text"), str)) \
        if isinstance(content, list) else ""


def transcript_refusals(path: Path, denied) -> tuple[int, int, str | None, bool]:
    """(worked, refused, first refused tool, last was refused) from a transcript's tool results, in order.

    denied holds the refused tool IDs, as a set or as {id: tool name}. A call that ran but failed counts as worked."""
    worked, refused, first, last = 0, 0, None, False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                msg = event.get("message") if isinstance(event, dict) and event.get("type") == "user" else None
                blocks = msg.get("content") if isinstance(msg, dict) else None
                for block in blocks if isinstance(blocks, list) else []:
                    if not isinstance(block, dict) or block.get("type") != "tool_result":
                        continue
                    key = block.get("tool_use_id")
                    listed = isinstance(key, str) and key in denied
                    hook = _HOOK_REFUSAL.match(result_text(block.get("content"))) if block.get("is_error") else None
                    last = bool(listed or hook)
                    if not last:
                        worked += 1
                        continue
                    refused += 1
                    if refused == 1:
                        name = denied.get(key) if listed and isinstance(denied, dict) else None
                        first = name or (hook.group(1) if hook else None) or None
    except OSError:
        return 0, 0, None, False
    return worked, refused, first, last


def worker_result(stdout: str, work: Path | None = None) -> tuple[dict, dict]:
    """Keep the final result and ordered tool IDs, never the verbose stream or tool inputs.

    With work (the worker's folder), output without tool results is checked against the session's own transcript."""
    outer, models, calls, results, refused = {}, [], {}, {}, set()
    text, last_stop = "", None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        role = event.get("type")
        if role == "result" or (not role and "result" in event):
            outer = event
            continue
        msg = event.get("message")
        if role not in ("assistant", "user") or not isinstance(msg, dict):
            continue
        if role == "assistant":
            models.append(msg.get("model"))
            last_stop = msg.get("stop_reason")
        blocks = msg.get("content")
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if role == "assistant" and block.get("type") == "text":
                text = block.get("text") or text
            if role == "assistant" and block.get("type") == "tool_use" and isinstance(block.get("id"), str):
                calls[block["id"]] = block.get("name")
            key = block.get("tool_use_id")
            if role == "user" and block.get("type") == "tool_result" and isinstance(key, str):
                results[key] = not block.get("is_error")
                content = block.get("content")
                if not results[key] and (_REFUSAL.search(str(content)) or _HOOK_REFUSAL.match(result_text(content))):
                    refused.add(key)

    if not outer:
        outer = {"is_error": True, "subtype": "missing_result", "result": text}
    if not outer.get("stop_reason") and last_stop:
        outer["stop_reason"] = last_stop
    if text and (incomplete(outer) or outer.get("is_error")):
        if not outer.get("result"):
            outer["result"] = text
        elif text != outer["result"]:
            outer["partial_text"] = text
    info = receipt(outer, models)
    denials = info["permission_denials"]
    denied = {d.get("tool_use_id") for d in denials}
    for key in sorted(refused - denied):
        denials.append({"tool_use_id": key, "tool_name": calls.get(key)})
        denied.add(key)
    if denials:
        outer["permission_denials"] = denials
    # A parallel call may finish out of order. Prefer invocation order over completion order.
    order = calls or results
    last = next(reversed(order), None)
    last_refused = last in denied if last else None
    recovered = bool(denied and denied.issubset(order) and not last_refused and results.get(last))
    names = {d.get("tool_use_id"): d.get("tool_name") for d in denials}
    first = next((names[key] for key in order if key in names), None) or next(iter(names.values()), None)
    count, worked, total, note = len(denials), sum(key not in denied for key in order), len(order), ""
    if not results:
        path = find_transcript(outer.get("session_id"), work) if work else None
        ran, hits, hit_tool, hit_last = transcript_refusals(path, names) if path else (0, 0, None, False)
        if ran or hits:
            worked, count, first = ran, max(count, hits), hit_tool or first
            total = worked + count
            last_refused = hit_last or bool(last_refused)
            recovered = bool(count and worked and not last_refused)
        elif denials and not calls:   # only the final result: each turn but the last is taken as one tool call
            turns = outer.get("num_turns")
            worked = max(0, (int(turns) if _number(turns) else 0) - 1 - count)
            recovered = worked > 0
            note = "; inferred from the turn count, " + ("transcript held no tool result" if path else "no transcript found")
            info["refusals_inferred"] = True
    info.update(tool_calls=total, last_tool_refused=last_refused, recovered=recovered)
    if count:
        info["refused"] = count
        if not recovered:
            reason = ("every tool call was refused" if not worked else "its last tool call was refused" if last_refused
                      else "permission refused without a confirmed successful final tool call")
            info["refusal_error"] = f"{reason} ({count} of {worked + count} refused, first: {first or 'unknown'}{note})"
    return outer, info


def run_one(cmd: list[str], folder: Path, template: str, timeout: int) -> dict:
    prompt = template.replace("{DIR}", str(folder)).replace("{NAME}", folder.name)
    row = {"folder": str(folder), "ok": False, "turns": None, "report": None, "error": None, **receipt({}, [])}
    if not prompt.strip():
        return row | {"error": "not sent: empty prompt", "cost_usd": 0, "cost_known": True}
    try:
        proc = run_tree(cmd, input=prompt, cwd=folder, env=worker_env(), timeout=timeout)
    except subprocess.TimeoutExpired:
        row["error"] = f"timed out after {timeout}s"
        return row
    outer, info = worker_result(proc.stdout, folder)
    refusal = info.pop("refusal_error", None)
    (folder / "result.json").write_text(json.dumps(outer | info, ensure_ascii=False), encoding="utf-8")
    (folder / "stderr.txt").write_text(proc.stderr, encoding="utf-8")
    row.update(info, turns=outer.get("num_turns"), report=outer.get("result"),
               stop=outer.get("stop_reason") or outer.get("subtype"))
    if outer.get("is_error") or incomplete(outer) or proc.returncode:
        detail = outer.get("result") or proc.stderr.strip()
        row["error"] = f"worker stopped ({row['stop']}, exit {proc.returncode}): {detail}"[:300]
        row["limit_hit"] = bool(LIMIT_PATTERN.search(row["error"]))
    elif refusal:
        row["error"] = refusal
    elif not isinstance(row["report"], str) or not row["report"].strip():
        row["error"] = "missing worker report"
    else:
        row["ok"] = True
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prompt-file", type=Path, required=True, help="Task template; {DIR} and {NAME} are filled per folder")
    ap.add_argument("--dirs", type=Path, nargs="+", required=True, help="One working folder per worker")
    ap.add_argument("--model", required=True, help="haiku, sonnet, opus or fable (or a full claude-* ID)")
    ap.add_argument("--effort", choices=EFFORTS, help="Worker reasoning effort (optional)")
    ap.add_argument("--tools", required=True, help='Built-in tools, comma-separated, e.g. "Bash,Read,Write,Edit,Glob,Grep"')
    ap.add_argument("--skills", choices=("on", "off"), default="off", help="on: load each folder's .claude/skills/")
    ap.add_argument("--budget-usd", type=float, required=True, help="Spending cap per worker")
    ap.add_argument("--jobs", type=int, required=True, help=f"Workers running at once (1-{MAX_JOBS})")
    ap.add_argument("--key-file", metavar="NAME",
                    help="A folder's key is the first line of <folder>/NAME; a folder without it is its own key")
    ap.add_argument("--per-key", type=int, help="With --key-file: at most this many workers of one key at once")
    ap.add_argument("--control", type=Path, metavar="FILE",
                    help="JSON file read about once a second while the wave runs: jobs, per_key, stagger, pause")
    ap.add_argument("--max-turns", type=int, default=100)
    ap.add_argument("--timeout", type=int, default=2700, help="Seconds per worker (default 2700)")
    ap.add_argument("--pulse-seconds", type=float, default=120,
                    help="Print a progress line this often while workers run (default 120, at most 3600; 0 = off)")
    ap.add_argument("--skill", type=Path, action="append", default=[],
                    help="Skill folder to copy into every working folder and keep (repeatable); turns skills on")
    ap.add_argument("--confirm-count", type=int, help=f"Required above {CONFIRM_ABOVE} folders: the exact count")
    ap.add_argument("--out", type=Path, help="Append one JSON summary line per worker here")
    ap.add_argument("--pass-env", metavar="NAME", action="append", default=[],
                    help="Also pass this environment variable to workers (repeatable); others are not passed, "
                    "and the session's own never are")
    a = ap.parse_args()
    PASS_ENV[:] = a.pass_env
    for s in a.skill:
        if not (s / "SKILL.md").is_file():
            ap.error(f"--skill {s}: no SKILL.md in that folder")
    if a.skill:
        a.skills = "on"
    try:
        check_model(a.model)
        tools = tool_list(a.tools, a.skills == "on")
    except ValueError as e:
        ap.error(str(e))
    if not 1 <= a.jobs <= MAX_JOBS:
        ap.error(f"--jobs must be between 1 and {MAX_JOBS}")
    if a.per_key is not None and a.per_key < 1:
        ap.error("--per-key must be 1 or more")
    if a.per_key is not None and not a.key_file:
        print("run_tool_worker: --per-key needs --key-file: name the file in each folder whose first line is its key",
              file=sys.stderr)
        return 4
    if a.max_turns <= 0 or a.timeout <= 0:
        ap.error("--max-turns and --timeout must be above 0")
    if not _number(a.budget_usd) or a.budget_usd <= 0:
        ap.error("--budget-usd must be above 0")
    if not 0 <= a.pulse_seconds <= MAX_PULSE:
        ap.error(f"--pulse-seconds must be 0 or more and at most {MAX_PULSE}")
    named = list(dict.fromkeys(s.resolve().name for s in a.skill))
    keep = named   # --skill: only the skills given are kept
    a.max_overhead_tokens = MAX_OVERHEAD_SKILLS if a.skills == "on" else MAX_OVERHEAD
    folders = [d.resolve() for d in a.dirs]
    if len(set(folders)) != len(folders):
        ap.error("give each worker a different folder")
    if a.skills == "on":
        roots = set(folders)
        inner = [str(folder) for folder in folders if roots.intersection(folder.parents)]
        if inner:
            print(f"run_tool_worker: working folders inside other working folders: {', '.join(inner)}", file=sys.stderr)
            return 5
        for source in a.skill:
            skill = source.resolve()
            if any(skill.is_relative_to(d) or d.is_relative_to(skill) for d in folders):
                ap.error("skill source and worker folders cannot overlap")
    missing = [str(d) for d in folders if not d.is_dir()]
    if missing:
        print(f"run_tool_worker: not a folder: {', '.join(missing)}", file=sys.stderr)
        return 5
    if len(folders) > CONFIRM_ABOVE and a.confirm_count != len(folders):
        print(f"run_tool_worker: {len(folders)} workers would start; pass --confirm-count {len(folders)} to go ahead",
              file=sys.stderr)
        return 5
    try:
        template = a.prompt_file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"run_tool_worker: cannot read the prompt file: {exc}", file=sys.stderr)
        return 4
    if not template.strip():
        ap.error("empty prompt file")
    executable = shutil.which("claude")
    if executable is None:
        print("run_tool_worker: the claude CLI is not on PATH", file=sys.stderr)
        return 5
    hooks = guard_hooks()
    excludes = parent_memory_files(folders) if a.skills == "on" else None
    guards = write_worker_settings(hooks, excludes)
    cmd = worker_cmd(a.model, tools, a.skills == "on", a.budget_usd, a.max_turns, a.effort, guards, named)
    if cmd[0] == "claude":
        cmd[0] = executable
    print(f"run_tool_worker: plan: {len(folders)} worker(s), model {a.model}"
          f"{', effort ' + a.effort if a.effort else ''}, tools {','.join(tools)}, skills {a.skills}, "
          f"{min(a.jobs, len(folders))} at a time, up to ${a.budget_usd:g} each plus one probe "
          f"(${a.budget_usd * (1 + len(folders)):g} in all, apart from any skill discovery)",
          file=sys.stderr)
    print(f"run_tool_worker: guards: {len(hooks)} PreToolUse hook group(s) from the user's settings apply to every worker"
          if hooks else "run_tool_worker: guards: no PreToolUse hooks in the user's settings, so none apply", file=sys.stderr)
    if excludes is not None:
        print(f"run_tool_worker: {len(excludes)} parent memory file(s) left out of every worker", file=sys.stderr)
    try:
        return run_all(a, cmd, folders, keep, template)
    finally:
        if guards:
            try:
                guards.unlink()
            except OSError:
                pass


def run_all(a, cmd: list[str], folders: list[Path], keep: list[str], template: str) -> int:
    for folder in folders:
        for s in a.skill:
            shutil.copytree(s, folder / ".claude" / "skills" / s.resolve().name, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "node_modules"))
    if keep:
        try:
            hidden = discover_hidden(cmd, folders, keep, a.jobs)   # every folder passes before any is written
            for folder, names in zip(folders, hidden):
                hide_skills(folder, names)
        except (OSError, RuntimeError, ValueError) as e:
            print(f"run_tool_worker: no worker started: {e}", file=sys.stderr)
            return 5
        print(f"run_tool_worker: skills kept: {', '.join(keep)}; all others switched off in each folder's "
              ".claude/settings.json", file=sys.stderr)

    p = probe(cmd, folders[0], 300)
    if p.get("model_ids"):
        print("run_tool_worker: probe models " + ", ".join(p["model_ids"]), file=sys.stderr)
    print("run_tool_worker: probe cost " + (f"${p['cost_usd']:.6f}" if p.get("cost_usd") is not None else "unknown"),
          file=sys.stderr)
    if "error" in p:
        print(f"run_tool_worker: no worker started: {p['error']}", file=sys.stderr)
        return 11 if p.get("limit_hit") else 12
    if p["input_tokens"] > a.max_overhead_tokens:
        print(f"run_tool_worker: no worker started: a worker would load {p['input_tokens']} tokens before its task, "
              f"over the {a.max_overhead_tokens} limit; something besides the bare setup is reaching it", file=sys.stderr)
        return 12
    print(f"run_tool_worker: load check passed: {p['input_tokens']} tokens before the task "
          f"(limit {a.max_overhead_tokens})", file=sys.stderr)

    lock = threading.Lock()
    state = {"cost": float(p.get("cost_usd") or 0), "unknown": int(p.get("cost_usd") is None), "stop": False}
    rows: list[dict] = []
    running: dict[Path, float] = {}   # folder -> when its worker started
    over = threading.Event()
    out = a.out.open("a", encoding="utf-8") if a.out else None

    def pulse():
        while not over.wait(a.pulse_seconds):
            with lock:
                if not running:
                    continue
                now = time.monotonic()
                names = ", ".join(f"{f.name} {int((now - start) // 60)}m" for f, start in running.items())
                print(f"run_tool_worker: still running: {names}; {len(rows)} of {len(folders)} finished, "
                      f"${state['cost']:.2f} so far", file=sys.stderr)

    changed = threading.Condition(lock)   # notified when a worker starts or finishes
    waiting = list(folders)
    busy: set[Path] = set()   # folders holding a slot: from the scheduler's start until their row is written
    keys = {f: folder_key(f, a.key_file) if a.key_file else str(f) for f in folders}
    live = {"jobs": a.jobs, "per_key": a.per_key, "stagger": 0, "pause": False}   # --control may change these
    last_start = [float("-inf")]   # when the last worker really started

    def job(folder: Path):
        with lock:
            running[folder] = last_start[0] = time.monotonic()
            changed.notify_all()
        try:
            r = run_one(cmd, folder, template, a.timeout)
        except BaseException as exc:   # raised again in the main thread, as the thread pool used to
            with lock:
                state.setdefault("crash", exc)
                running.pop(folder, None)
                busy.discard(folder)
                changed.notify_all()
            return
        if a.key_file:
            r["key"] = keys[folder]
        with lock:
            running.pop(folder, None)
            state["cost"] += float(r.get("cost_usd") or 0)
            state["unknown"] += int(r.get("cost_usd") is None)
            cost = f"${r['cost_usd']:.6f}" if r.get("cost_usd") is not None else "cost unknown"
            if r.get("limit_hit"):
                state["stop"] = True
            rows.append(r)
            done = f"done, {r['refused']} tool call(s) refused" if r.get("refused") else "done"
            print(f"run_tool_worker: {folder.name}: {done if r['ok'] else 'ERROR ' + str(r['error'])}"
                  f" ({r.get('turns')} turns, {cost})", file=sys.stderr)
            if out and not out.closed:   # closed only if the launcher gave up waiting for this worker on its way out
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
                out.flush()
            # The slot frees only now, so a limit this worker hit stops the next start, and the row is counted.
            busy.discard(folder)
            changed.notify_all()

    # Without a pulse a long run printed nothing until its first worker finished.
    beat = threading.Thread(target=pulse, daemon=True) if a.pulse_seconds else None
    if beat:
        beat.start()

    def next_folder() -> Path | None:
        """The first waiting folder whose key is under its cap, taken off the queue; None when none may start."""
        if live["pause"] or len(busy) >= live["jobs"]:
            return None
        # A stagger counts from when the last worker really started, so it waits for that start first.
        if live["stagger"] and (len(busy) > len(running) or time.monotonic() - last_start[0] < live["stagger"]):
            return None
        cap = live["per_key"]
        held = collections.Counter(keys[f] for f in busy)
        for i, folder in enumerate(waiting):
            if cap is None or held[keys[folder]] < cap:
                return waiting.pop(i)
        return None

    threads: list[threading.Thread] = []
    STOPPING.clear()
    _WARNED.clear()
    read_at = float("-inf")
    # POSIX: each worker leads its own session, so a terminal's hang-up or a plain `kill` no longer reaches it.
    # Those signals become a normal exit here, which stops every worker's tree on the way out.
    old_handlers = {}
    if os.name != "nt" and threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGTERM, signal.SIGHUP):
            old_handlers[sig] = signal.signal(sig, _exit_on_signal)
    try:
        # The scheduler runs here, in the main thread, and never blocks for long, so Ctrl+C reaches it at once.
        with lock:
            while waiting or busy:
                if "crash" in state:
                    raise state["crash"]
                if state["stop"]:
                    waiting.clear()
                if a.control and time.monotonic() - read_at >= CONTROL_EVERY:
                    read_control(a.control, live, bool(a.key_file))
                    read_at = time.monotonic()
                folder = next_folder()
                if folder:
                    busy.add(folder)
                    t = threading.Thread(target=job, args=(folder,), daemon=True)
                    threads.append(t)
                    t.start()
                    continue
                stagger_left = live["stagger"] - (time.monotonic() - last_start[0])
                changed.wait(min(0.1, max(0.005, stagger_left)))
    except BaseException:   # interrupted, or exiting on an error: stop every running worker's whole tree
        kill_all_trees()
        raise
    finally:
        for sig, handler in old_handlers.items():
            signal.signal(sig, handler)
        for t in threads:   # each ends soon: its worker finished or was just stopped
            t.join(30)
        over.set()
        if beat:
            beat.join()
        if out:
            with lock:
                out.close()
    bad = [r for r in rows if not r["ok"]]
    skipped = len(folders) - len(rows)
    refused = sum(bool(r.get("refused")) for r in rows)
    print(f"run_tool_worker: {len(rows) - len(bad)}/{len(rows)} finished cleanly"
          + (f"; {refused} with refused calls" if refused else "") + "; reported cost "
          f"including probe ${state['cost']:.6f}, {state['unknown']} unknown"
          + (f"; stopped on a limit, {skipped} not started" if state["stop"] else ""), file=sys.stderr)
    if state["stop"]:
        return 11
    return 10 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
