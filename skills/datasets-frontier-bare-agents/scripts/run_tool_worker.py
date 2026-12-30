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
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bare  # noqa: E402
from bare import CONFIRM_ABOVE, EFFORTS, LIMIT_PATTERN, MAX_JOBS, MODELS, check_model, load_tokens  # noqa: E402,F401
from bare import STOPPING, WorkerTree, _WARNED, kill_all_trees, run_tree, warn_once  # noqa: E402

from run_oneshot import incomplete, receipt  # noqa: E402

SYSTEM_PROMPT = ("You are a bare worker in a throwaway folder. Do the task in the user message "
                 "inside the current folder only, then stop with a short report.")
# Added when --skill names skills. The skills that ask before they start go on in a headless run
# only when the task names them, and a worker cannot see the launcher's options.
NAMED_SKILLS = (" The task names these skills: {names}. Start any of them that fits without asking first; "
                "every other question or limit in a skill still holds.")
PASS_ENV: list[str] = []   # from --pass-env
OPTIONS = {"json_answer": False}   # from --json-answer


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
        hooks = (json.loads(path.read_text(encoding="utf-8-sig")).get("hooks") or {}).get("PreToolUse") or []
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError) as exc:
        warn_once(f"user settings {path}: guard hooks not readable ({exc}); no guard hooks from it apply to the workers")
        return []
    if not isinstance(hooks, list):
        warn_once(f"user settings {path}: hooks.PreToolUse is not a list; no guard hooks from it apply to the workers")
        return []
    return hooks


def guard_deny(settings_path: Path | None = None) -> list[str]:
    """The permissions.deny rules in the user's settings. Workers load no user settings, so without these a worker
    with a shell tool could run what the user's own chat is refused. Nothing that allows is carried."""
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    path = settings_path or (Path(config) if config else Path.home() / ".claude") / "settings.json"
    try:
        deny = json.loads(path.read_text(encoding="utf-8-sig")).get("permissions", {}).get("deny", [])
        if not isinstance(deny, list) or not all(isinstance(rule, str) for rule in deny):
            raise ValueError("permissions.deny is not a list of rules")
    except FileNotFoundError:
        return []
    except (OSError, ValueError, AttributeError) as exc:
        warn_once(f"user settings {path}: deny rules not readable ({exc}); none apply to the workers")
        return []
    return deny


def ancestor_excludes(folders: list[Path]) -> list[str]:
    """Exact ancestor paths, computed without opening or inspecting any instruction files."""
    names = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
    roots = {Path(folder).resolve() for folder in folders}   # a relative path's parents stop at "."
    parents = {parent for root in roots for parent in root.parents}
    paths = {parent / name for parent in parents for name in names}
    # A worker folder above another one keeps its own instructions, as in parent_memory_files.
    return sorted(path.as_posix() for path in paths if not roots.intersection(path.parents))


def parent_memory_files(folders: list[Path]) -> list[str]:
    """The memory files and rules folders that exist above the worker folders, never one inside a worker folder.
    Checked, never read. A rules folder is given as a glob pattern for every file in it, as claudeMdExcludes takes
    it. A character of its path that a glob would read as its own is given as `?`, which matches any one character."""
    names = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")
    roots = {Path(folder).resolve() for folder in folders}
    parents = {parent for root in roots for parent in root.parents}
    found = {parent / name for parent in parents for name in names if os.path.isfile(parent / name)}
    rules = {parent / ".claude/rules" for parent in parents if os.path.isdir(parent / ".claude/rules")}
    return sorted(re.sub(r"[][(){}*?\\]", "?", path.as_posix()) + "/**" if path in rules else path.as_posix()
                  for path in found | rules if not roots.intersection(path.parents))


def write_guard_settings(hooks: list, excludes: list[str] | None = None, deny: list[str] | None = None) -> Path | None:
    """Pass guards unchanged and scope parent exclusions to this launch only."""
    settings = {}
    if hooks:
        settings["hooks"] = {"PreToolUse": hooks}
    if excludes:
        settings["claudeMdExcludes"] = excludes
    if deny:
        settings["permissions"] = {"deny": deny}
    if not settings:
        return None
    fd, name = tempfile.mkstemp(prefix="bare-agents-guards-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(settings, f)
    except BaseException:   # it holds the user's hook commands: a cut-off copy is not left behind
        _remove(name)
        raise
    return Path(name)


def write_worker_settings(hooks: list, excludes: list[str] | None, deny: list[str] | None = None) -> Path | None:
    """The settings file for this launch's workers: the guards unchanged, plus the memory files to leave out."""
    return write_guard_settings(hooks, excludes, deny)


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

    The process is stopped as soon as that event arrives. Its first model call may already have been sent by then;
    any cost of that call is not in the reported cost."""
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


def skill_set_key(folder: Path, keep: list[str], stop: threading.Event | None = None):
    """Folders with equal keys list the same skills: same parent folder and byte for byte the same .claude tree.

    Whatever could make two such folders differ gives the folder itself, so it is never grouped: a kept skill that
    is not on disk, a repository of its own, a link, a setting besides skillOverrides, or a file that cannot be read.
    Finder's .DS_Store files are left out of the tree: opening a folder writes one, and it is never a skill.
    Setting stop ends the reading at the next file or block; the key is then of no use."""
    root = folder / ".claude"
    tree = []

    def check_stop() -> None:
        if stop is not None and stop.is_set():
            raise ValueError("stopped")

    def is_settings(path: Path, name: str) -> bool:
        """Whether Claude Code would open this file as the folder's settings file."""
        folded = name.casefold()
        if folded not in ("settings.json", "settings.local.json"):
            return False
        if name == folded:
            return True
        try:   # another case: a settings file only where the file system opens it by the lower-case name too
            return os.path.samefile(path, root / folded)
        except FileNotFoundError:
            return False

    def read(path: Path) -> None:
        check_stop()
        info = path.lstat()
        # Windows junctions are not symlinks to Python, but they are reparse points.
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError("a link")
        name = path.relative_to(root).as_posix()
        if stat.S_ISDIR(info.st_mode):
            tree.append((name, None))
            for child in sorted(path.iterdir()):
                read(child)
        elif stat.S_ISREG(info.st_mode):
            if path.name == ".DS_Store":   # Finder's view state: never a skill or a setting
                return
            digest = hashlib.sha256()
            # casefold: Windows opens Settings.json as settings.json; a file system that tells the two apart does not
            if is_settings(path, name):
                data = path.read_bytes()
                if set(json.loads(data)) - {"skillOverrides"}:
                    raise ValueError("other settings")   # a plugin, for one, can be installed for a single path
                digest.update(data)
            else:
                with path.open("rb") as f:   # in blocks: a skill's assets can be large
                    while block := f.read(1 << 20):
                        check_stop()
                        digest.update(block)
            tree.append((name, digest.hexdigest()))
        else:
            raise ValueError("not a plain file")

    try:
        if os.path.lexists(folder / ".git") or not all((root / "skills" / k / "SKILL.md").is_file() for k in keep):
            return folder
        read(root)
    except (OSError, ValueError, TypeError):
        return folder
    return folder.parent, tuple(tree)


def discover_hidden(cmd: list[str], folders: list[Path], keep: list[str], jobs: int) -> list[list[str]]:
    """Each folder's skills to hide, in the order given, read at most 4 folders at a time.

    Folders that hold the same skill set (skill_set_key) share one start of claude; any other folder gets its own.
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

    first = {}   # key -> the first folder that has it, the one that is read

    # POSIX: each discovery leads its own session, so these signals must stop it from here, as in run_all.
    with (bare.exit_on_signals(),
          concurrent.futures.ThreadPoolExecutor(max_workers=min(jobs, len(folders), 4)) as pool):
        try:
            # Large .claude trees are hashed side by side; the same short waits let Ctrl+C through here too.
            # A single folder has nothing to be grouped with, so it is its own key, unread.
            hashing = [pool.submit(skill_set_key, folder, keep, stop) for folder in folders] if len(folders) > 1 else []
            while concurrent.futures.wait(hashing, timeout=0.1).not_done:
                pass
            keys = [f.result() for f in hashing] if hashing else list(folders)
            for key, folder in zip(keys, folders):
                first.setdefault(key, folder)
            futures = {key: pool.submit(check, folder) for key, folder in first.items()}
            while concurrent.futures.wait(futures.values(), timeout=0.1).not_done:   # short waits, so Ctrl+C gets through
                pass
        except BaseException:   # leaving the pool waits for its threads, so stop what they run first
            stop.set()
            kill_all_trees()
            raise
    lists = {key: f.result() for key, f in futures.items()}
    if len(first) < len(folders):
        print(f"run_tool_worker: skill list read in {len(first)} of {len(folders)} folders; each other folder has "
              "the same .claude content as one of them", file=sys.stderr)
    return [lists[key] for key in keys]


def _remove(path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def replace_text(path: Path, text: str, errors: str | None = None) -> None:
    """Write text to a new file beside path, then move it into place: a write that fails or is interrupted leaves
    the file that was there whole. The new file is never opened through a link. Raises OSError."""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors=errors) as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if os.name != "nt":   # mkstemp makes it the owner's alone: keep the file's mode, or give a new one the usual
            mask = os.umask(0)
            os.umask(mask)
            os.chmod(name, stat.S_IMODE(path.stat().st_mode) if path.is_file() and not path.is_symlink() else 0o666 & ~mask)
        os.replace(name, path)
    except BaseException:
        _remove(name)
        raise


def read_settings(path: Path):
    """A folder's settings.json parsed; a file that cannot be read or parsed raises ValueError naming it."""
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:   # UnicodeDecodeError and JSONDecodeError are ValueErrors without the path
        raise ValueError(f"{path}: not readable as JSON ({exc})") from exc


def unhide_skills(folder: Path, keep: list[str]) -> None:
    """Clear the "off" an earlier run left on a kept skill, keeping every other setting and override."""
    path = folder / ".claude" / "settings.json"
    if not path.exists():
        return
    data = read_settings(path)
    if not isinstance(data, dict):   # as hide_skills, and before discovery is paid for
        raise ValueError(f"{path}: not a JSON object")
    overrides = data.get("skillOverrides")
    if not isinstance(overrides, dict) or not any(overrides.get(k) == "off" for k in keep):
        return
    data["skillOverrides"] = {n: v for n, v in overrides.items() if n not in keep or v != "off"}
    replace_text(path, json.dumps(data, indent=2) + chr(10))


def hide_skills(folder: Path, names: list[str]) -> None:
    """Switch the named skills off for this folder, keeping any other settings already there."""
    path = folder / ".claude" / "settings.json"
    data = {}
    if path.exists():
        data = read_settings(path)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: not a JSON object")
    overrides = data.get("skillOverrides") or {}
    if not isinstance(overrides, dict):
        raise ValueError(f"{path}: skillOverrides is not a JSON object")
    overrides = dict(overrides)
    overrides.update({n: "off" for n in names})
    data["skillOverrides"] = overrides
    path.parent.mkdir(parents=True, exist_ok=True)
    replace_text(path, json.dumps(data, indent=2) + chr(10))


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
    # An int (or bool) is never formatted as a float: a huge per_key would overflow.
    return json.dumps(v) if isinstance(v, int) or v is None else f"{v:g}"


def read_control(path: Path, live: dict, has_keys: bool) -> None:
    """Apply the good values in the control file to live, printing one line for each change. A missing file, bad
    JSON or a bad value changes nothing and gets one stderr warning per distinct problem; the last good values stay."""
    keep = "; keeping the last good values"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        warn_once(f"control file {path}: not found{keep}")
        return
    except (OSError, ValueError, RecursionError) as exc:   # RecursionError: JSON nested too deeply to parse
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


_REFUSAL = re.compile(   # how Claude Code's own permission refusals begin; never free text from a command
    r"\s*(?:Claude requested permissions? to |Permission to use \S.*? has been denied)", re.S)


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
    for line in stdout.split("\n"):   # not splitlines(): it also splits on U+2028, U+2029 and U+0085 inside JSON strings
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
                shown = result_text(block.get("content"))
                if not results[key] and (_REFUSAL.match(shown) or _HOOK_REFUSAL.match(shown)):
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
    swaps = bare.model_swaps(stdout)   # only the CLI's own event: a worker's helper may run on another model by design
    if swaps:
        info["model_swap"] = swaps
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
            total = worked + count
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


def file_mark(path: Path) -> tuple | None:
    """Changes when the file is replaced or edited. A link is never followed; None when nothing can be seen there."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def folder_marks(folder: Path) -> dict:
    """Where the folder really is, and the state of the files the launcher writes there; taken before the worker starts."""
    return {".": os.path.realpath(folder)} | {name: file_mark(folder / name) for name in ("result.json", "stderr.txt")}


def save_files(folder: Path, files: dict[str, str], before: dict | None = None) -> None:
    """Write the launcher's own files as new files, never through a link; raises OSError when one cannot be written.

    A file or link the worker itself left under such a name is kept as worker-<name>; an earlier run's is removed."""
    before = before or folder_marks(folder)
    if os.path.realpath(folder) != before["."]:
        raise OSError(f"{folder} now leads to another folder")
    for name, text in files.items():
        path, aside = folder / name, None
        mark = file_mark(path)
        if mark and mark != before[name] and (_is_link(path) or not path.is_dir()):
            aside, n = folder / f"worker-{name}", 1
            while os.path.lexists(aside):
                n += 1
                aside = folder / f"worker-{n}-{name}"
            os.rename(path, aside)
        elif mark and _is_link(path):
            os.unlink(path)   # removes a link, not what it points to
        # An earlier run's file stays until the new one is whole; a real folder under that name raises.
        replace_text(path, text, errors="replace")
        if aside:
            try:
                print(f"run_tool_worker: {folder.name}: the worker's own {name} was kept as {aside.name}", file=sys.stderr)
            except (OSError, ValueError):
                pass   # nobody reads standard error any more: the files and the row still count


def timed_out(row: dict, folder: Path, exc: subprocess.TimeoutExpired, timeout: int, before: dict | None = None) -> dict:
    """A stopped worker's row. What it streamed before the stop is kept as partial_text, never as a report, and
    result.json is rewritten marked timed_out, so an earlier run's file cannot pass for this run's."""
    stdout, stderr = (s.decode("utf-8", "replace") if isinstance(s, bytes) else s or "" for s in (exc.output, exc.stderr))
    outer, info = worker_result(stdout)
    info.pop("refusal_error", None)
    session = None
    for line in stdout.split("\n"):   # as in worker_result
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get("session_id"), str):
            session = event["session_id"]
            break
    partial = outer.get("partial_text") or outer.get("result") or None
    saved = {"is_error": True, "subtype": "timed_out", "timed_out": True, "result": None, "partial_text": partial,
             "session_id": session}
    error = f"timed out after {timeout}s"
    try:   # the text may hold half an emoji (a lone surrogate), and the worker may have removed its own folder
        save_files(folder, {"result.json": json.dumps(saved | info, ensure_ascii=False), "stderr.txt": stderr}, before)
        drop_aside(folder)
    except OSError as write_error:
        error += f"; could not write its result files: {write_error}"
    row.update(info, partial_text=partial, session_id=session, stop="timed_out",
               limit_hit=bare.limit_hit(stderr, stdout), error=error)
    return row


def set_aside(folder: Path, moved: dict) -> None:
    """Move an earlier run's result files to prev-<name> before a worker starts, so a launcher stopped mid-run
    leaves no file that reads as this run's. What was moved is added to moved; raises OSError."""
    for name in ("result.json", "stderr.txt"):
        path = folder / name
        if file_mark(path) and (_is_link(path) or not path.is_dir()):   # a real folder is left for save_files to refuse
            os.replace(path, folder / f"prev-{name}")
            moved[name] = folder / f"prev-{name}"


def put_back(folder: Path, moved: dict) -> None:
    """The worker never started: its folder keeps the earlier answer under its own name."""
    for name, aside in moved.items():
        try:
            os.replace(aside, folder / name)
        except OSError:
            pass


def drop_aside(folder: Path) -> None:
    """This run's files are written: an earlier run's, set aside by this run or by one that was stopped, are removed."""
    for name in ("result.json", "stderr.txt"):
        if file_mark(folder / name):
            _remove(folder / f"prev-{name}")


def was_started(exc: OSError) -> bool:
    """True only when a worker process existed: a frame the error passed through holds a tree with its process.
    Anything else (no folder, no program, no free handle for the pipes) is a worker that never ran."""
    tb = exc.__traceback__
    while tb:
        if any(isinstance(v, WorkerTree) and hasattr(v, "proc") for v in tb.tb_frame.f_locals.values()):
            return True
        tb = tb.tb_next
    return False


def run_one(cmd: list[str], folder: Path, template: str, timeout: int) -> dict:
    prompt = template.replace("{DIR}", str(folder)).replace("{NAME}", folder.name)
    row = {"folder": str(folder), "ok": False, "turns": None, "report": None, "error": None, "answer_form": None,
           **receipt({}, [])}
    if not prompt.strip():
        return row | {"error": "not sent: empty prompt", "cost_usd": 0, "cost_known": True}
    moved: dict = {}
    try:   # nothing is started yet: a folder that cannot be prepared keeps its earlier answer
        set_aside(folder, moved)
        before = folder_marks(folder)
    except OSError as exc:
        put_back(folder, moved)
        return row | {"error": f"not sent: the folder could not be made ready for a new result: {exc}",
                      "cost_usd": 0, "cost_known": True}
    try:
        proc = run_tree(cmd, input=prompt, cwd=folder, env=worker_env(), timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return timed_out(row, folder, exc, timeout, before)
    except OSError as exc:   # the folder was removed while it waited: one failed row, the other workers go on
        if was_started(exc):
            # It ran and may have spent: a total that sums the rows must not count this one as free.
            return row | {"error": f"the worker failed while it ran: {exc}", "cost_usd": None, "cost_known": False}
        put_back(folder, moved)
        return row | {"error": f"could not start the worker: {exc}", "cost_usd": 0, "cost_known": True}
    outer, info = worker_result(proc.stdout, folder)
    refusal = info.pop("refusal_error", None)
    unwritten = None
    try:   # as in timed_out: a lone surrogate or a removed folder must not stop the other workers
        save_files(folder, {"result.json": json.dumps(outer | info, ensure_ascii=False), "stderr.txt": proc.stderr}, before)
    except OSError as write_error:
        unwritten = f"could not write its result files: {write_error}"
    else:
        drop_aside(folder)
    row.update(info, turns=outer.get("num_turns"), report=outer.get("result"),
               stop=outer.get("stop_reason") or outer.get("subtype"))
    # Where the report's one JSON object is (whole, fence, embedded or None). Informs only: ok is not changed.
    form, found, start, end = bare.find_answer_object(row["report"]) if isinstance(row["report"], str) else (None, None, -1, -1)
    row["answer_form"] = form
    if OPTIONS["json_answer"] and found is not None:
        # Opt-in: hand the caller the parsed object, and say so when prose around it was left out.
        row["answer"], row["answer_recovered"] = found, form != "whole"
        if form != "whole":
            row["answer_note"] = f"{len(row['report'].strip()) - (end - start)} characters outside the JSON object were left out"
    if outer.get("is_error") or incomplete(outer) or proc.returncode:
        detail = outer.get("result") or proc.stderr.strip()
        row["error"] = f"worker stopped ({row['stop']}, exit {proc.returncode}): {detail}"[:300]
        # Only the CLI's error channels: the result can hold the worker's own last text, which may say "429".
        row["limit_hit"] = bare.limit_hit(proc.stderr, proc.stdout)
    elif refusal:
        row["error"] = refusal
    elif row.get("model_swap"):
        row["error"] = bare.swap_error(row["model_swap"])
    elif not isinstance(row["report"], str) or not row["report"].strip():
        row["error"] = "missing worker report"
    else:
        row["ok"] = True
    if unwritten:
        row["ok"] = False
        row["error"] = f"{row['error']}; {unwritten}" if row["error"] else unwritten
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--prompt-file", type=Path, required=True, help="Task template; {DIR} and {NAME} are filled per folder")
    ap.add_argument("--dirs", type=Path, nargs="+", required=True, help="One working folder per worker")
    ap.add_argument("--model", required=True, help="haiku, sonnet, opus or fable (or a full claude-* ID)")
    ap.add_argument("--effort", choices=EFFORTS, help="Worker reasoning effort (optional)")
    ap.add_argument("--tools", required=True, help='Built-in tools, comma-separated, e.g. "Bash,Read,Write,Edit,Glob,Grep"')
    ap.add_argument("--skills", choices=("on", "off"), default="off", help="on: load each folder's .claude/skills/")
    ap.add_argument("--budget-usd", type=float, required=True, help="Budget per worker, probe and possible discovery call. No total cap.")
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
                    help="Copy a skill into each fresh job folder (repeatable). Replaces same-name copies, edits project "
                         "settings and starts discovery, which can cost extra outside the printed estimate.")
    ap.add_argument("--confirm-count", type=int, help=f"Required above {CONFIRM_ABOVE} folders: the exact count; checked whenever given")
    ap.add_argument("--out", type=Path, help="Append one JSON summary line per worker here")
    ap.add_argument("--json-answer", action="store_true",
                    help="Add the report's one JSON object to each row as `answer`, with `answer_recovered` true when prose "
                         "or a fence around it was left out. `ok` is never changed")
    ap.add_argument("--pass-env", metavar="NAME", action="append", default=[],
                    help="Also pass this environment variable to workers (repeatable); others are not passed, "
                    "and the session's own never are")
    a = ap.parse_args()
    PASS_ENV[:] = a.pass_env
    OPTIONS["json_answer"] = a.json_answer
    for s in a.skill:
        if not (s / "SKILL.md").is_file():
            try:   # a case-sensitive file system: skill.md is there, but it is not SKILL.md
                near = sorted(n for n in os.listdir(s) if n != "SKILL.md" and n.casefold() == "skill.md")
            except OSError:
                near = []
            if near:
                ap.error(f"--skill {s}: found {near[0]}; it must be named exactly SKILL.md")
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
    if a.timeout > threading.TIMEOUT_MAX:   # a longer wait overflows and would end the wave
        ap.error(f"--timeout must be at most {int(threading.TIMEOUT_MAX)}")
    if not _number(a.budget_usd) or a.budget_usd <= 0:
        ap.error("--budget-usd must be above 0")
    if not 0 <= a.pulse_seconds <= MAX_PULSE:
        ap.error(f"--pulse-seconds must be 0 or more and at most {MAX_PULSE}")
    sources = {s.resolve() for s in a.skill}
    # Windows and macOS volumes hold names that differ only by case or Unicode form as one folder; Linux keeps them apart.
    apart = sys.platform not in ("win32", "cygwin", "darwin")
    fold = (lambda n: n) if apart else (lambda n: unicodedata.normalize("NFC", n).casefold())
    if len({fold(s.name) for s in sources}) != len(sources):   # they would be copied into one folder
        ap.error("different --skill folders cannot share a name")
    named = list(dict.fromkeys(s.resolve().name for s in a.skill))
    if not all(named):   # D:\ has no name: its copy would replace .claude/skills itself
        ap.error("--skill cannot be a drive or share root")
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
    # Two spellings of one folder (another case on a case-insensitive volume) resolve to different paths.
    seen = set()
    for d in folders:
        try:
            info = d.stat()
        except OSError:
            continue
        if info.st_ino and (info.st_dev, info.st_ino) in seen:   # st_ino is 0 where the file system has none
            ap.error("give each worker a different folder")
        seen.add((info.st_dev, info.st_ino))
    # --skill copies into .claude and switches the other skills off in its settings. Through a link, that would change the real project.
    try:
        linked = [str(p) for d in folders for p in (d / ".claude", d / ".claude" / "skills", d / ".claude" / "settings.json") if a.skill and _is_link(p)]
    except OSError as exc:
        print(f"run_tool_worker: no worker started: cannot look at a worker's .claude folder: {exc}", file=sys.stderr)
        return 5
    if linked:
        print(f"run_tool_worker: {', '.join(linked)} is a link, and --skill would change what it points to; "
              "put a copy in the worker's folder instead. No worker started.", file=sys.stderr)
        return 5
    if a.confirm_count != len(folders) and (a.confirm_count is not None or len(folders) > CONFIRM_ABOVE):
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
        print("run_tool_worker: the claude CLI is not on PATH (a shell alias or function does not count; add the folder "
              "that holds claude, e.g. ~/.local/bin or ~/.claude/local, to the PATH this launcher is started with)",
              file=sys.stderr)
        return 5
    hooks = guard_hooks()
    deny = guard_deny()
    excludes = parent_memory_files(folders) if a.skills == "on" else None
    guards = None
    try:   # from the write on: the file holds the user's hook commands and is removed however the launch ends
        try:
            guards = write_worker_settings(hooks, excludes, deny)
        except OSError as exc:
            print(f"run_tool_worker: no worker started: cannot write the workers' settings file: {exc}", file=sys.stderr)
            return 5
        if (hooks or deny) and not guards:   # never say the guards apply when no file carries them
            print("run_tool_worker: no worker started: the guard hooks were not written to a settings file", file=sys.stderr)
            return 5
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
        if deny:
            print(f"run_tool_worker: guards: {len(deny)} deny rule(s) from the user's settings apply to every worker", file=sys.stderr)
        if excludes is not None:
            print(f"run_tool_worker: {len(excludes)} parent memory file(s) or rules folder(s) left out of every worker", file=sys.stderr)
        return run_all(a, cmd, folders, keep, template)
    finally:
        if guards:
            try:
                guards.unlink()
            except OSError:
                pass


def run_all(a, cmd: list[str], folders: list[Path], keep: list[str], template: str) -> int:
    """Open --out before anything is copied or spent, and hold that one handle until the wave ends."""
    try:
        target = getattr(a, "out", None)            # a caller that builds its own arguments may leave --out unset
        out = target.open("a", encoding="utf-8", errors="replace") if target else None   # a row may hold a lone surrogate
    except OSError as exc:
        print(f"run_tool_worker: no worker started: cannot open the --out file: {exc}", file=sys.stderr)
        return 4
    try:
        return run_wave(a, cmd, folders, keep, template, out)
    finally:
        if out:
            out.close()   # does nothing when the wave already closed it


def _is_link(path: Path) -> bool:
    """True for a symlink or a Windows junction (a reparse point); False when nothing is there."""
    try:
        info = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    # A cloud folder's files are reparse points as well, so only a tag that stands for another path is a link.
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400 and getattr(info, "st_reparse_tag", 0x20000000) & 0x20000000)


def fresh_skill_folder(folder: Path, name: str) -> Path:
    """Where a skill is copied in this working folder, cleared first so the copy matches its source.

    A link left there is removed, never followed, and an old copy is deleted. A link above it raises OSError:
    deleting or copying through it would reach outside the working folder."""
    dest = folder / ".claude" / "skills" / name
    for parent in (dest.parent.parent, dest.parent):
        if _is_link(parent):
            raise OSError(f"{parent} is a link, so the copy would leave the working folder")
    if _is_link(dest):
        try:
            os.unlink(dest)
        except OSError:
            os.rmdir(dest)   # a junction on a Python whose unlink does not remove one
    elif dest.is_dir():
        def writable(func, path, _exc):   # Windows refuses to delete a read-only file, such as a copied .git object
            if os.name != "nt" or func not in (os.unlink, os.rmdir):
                raise   # not a removal, or not Windows, where chmod follows a link: the OSError goes to the caller as it is
            os.chmod(path, stat.S_IWRITE)
            func(path)
        shutil.rmtree(dest, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))
    elif os.path.lexists(dest):
        os.unlink(dest)   # a plain file, such as half an earlier copy
    return dest


def run_wave(a, cmd: list[str], folders: list[Path], keep: list[str], template: str, out) -> int:
    try:
        for folder in folders:
            for s in a.skill:
                shutil.copytree(s, fresh_skill_folder(folder, s.resolve().name), dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "node_modules"))
    except OSError as e:   # shutil.Error is one too
        print(f"run_tool_worker: no worker started: cannot copy a skill: {e}", file=sys.stderr)
        return 5
    if keep:
        try:
            for folder in folders:   # before discovery, which may not list a skill that is still off
                unhide_skills(folder, keep)
            hidden = discover_hidden(cmd, folders, keep, a.jobs)   # every folder passes before any skill is hidden
            for folder, names in zip(folders, hidden):
                hide_skills(folder, names)
        except (OSError, RuntimeError, ValueError) as e:
            print(f"run_tool_worker: no worker started: {e}", file=sys.stderr)
            return 5
        print(f"run_tool_worker: skills kept: {', '.join(keep)}; all others switched off in each folder's "
              ".claude/settings.json", file=sys.stderr)

    STOPPING.clear()
    # POSIX: the probe leads its own session too, so these signals must stop it from here, as for the wave below.
    with bare.exit_on_signals():
        try:
            p = probe(cmd, folders[0], min(a.timeout, 300))
        except BaseException:   # interrupted or exiting on a signal: stop the probe's whole tree
            kill_all_trees()
            raise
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
    # Skills on: each folder loads its own .claude content and CLAUDE.md, so one probe cannot speak for the others.
    scope = (f"; measured only in {folders[0]}, the other {len(folders) - 1} folder(s) were not checked"
             if getattr(a, "skills", "off") == "on" and len(folders) > 1 else "")
    print(f"run_tool_worker: load check passed: {p['input_tokens']} tokens before the task "
          f"(limit {a.max_overhead_tokens}){scope}", file=sys.stderr)

    lock = threading.Lock()
    state = {"cost": float(p.get("cost_usd") or 0), "unknown": int(p.get("cost_usd") is None), "stop": False}
    rows: list[dict] = []
    running: dict[Path, float] = {}   # folder -> when its worker started
    over = threading.Event()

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
    if a.key_file and all(keys[f] == str(f) for f in folders):   # a wrong name, or wrong case on Linux and macOS
        print(f"run_tool_worker: --key-file {a.key_file}: no folder has that file with a first line (the name must "
              "match exactly, capitals included, on Linux and macOS); every folder is its own key, so --per-key "
              "limits nothing", file=sys.stderr)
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
            try:
                state["cost"] += float(r.get("cost_usd") or 0)
                state["unknown"] += int(r.get("cost_usd") is None)
                cost = f"${r['cost_usd']:.6f}" if r.get("cost_usd") is not None else "cost unknown"
                if r.get("limit_hit"):
                    state["stop"] = True
                rows.append(r)
                # The --out line first: it is the durable record, and the progress print fails on a closed stderr.
                if out and not out.closed:   # closed only if the launcher gave up waiting for this worker on its way out
                    out.write(json.dumps(r, ensure_ascii=False) + "\n")
                    out.flush()
                done = f"done, {r['refused']} tool call(s) refused" if r.get("refused") else "done"
                print(f"run_tool_worker: {folder.name}: {done if r['ok'] else 'ERROR ' + str(r['error'])}"
                      f" ({r.get('turns')} turns, {cost})", file=sys.stderr)
            except BaseException as exc:   # a full disk or a closed stderr: raised again in the main thread
                state.setdefault("crash", exc)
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
    try:
        with bare.exit_on_signals():
            try:
                # The scheduler runs here, in the main thread, and never blocks for long, so Ctrl+C reaches it at once.
                with lock:
                    while waiting or busy or "crash" in state:   # the last worker's crash must be raised too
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
                        # Only a stagger still counting down needs a shorter wait; starts and finishes notify.
                        changed.wait(min(0.1, max(0.005, stagger_left)) if stagger_left > 0 else 0.1)
            except BaseException:   # interrupted, or exiting on an error: stop every running worker's whole tree
                kill_all_trees()
                raise
    finally:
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
