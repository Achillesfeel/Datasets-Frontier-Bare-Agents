#!/usr/bin/env python3
"""Work out how many bare agents this machine can run at once: a low, a middle and an upper setting.

How many agents run well side by side depends on the user's own machine and plan, so nothing is assumed. This
script reads the machine (logical processors, free memory, mains or battery), runs a short timed probe to see
whether the processor keeps its speed when every core is busy, and prints three settings for `--jobs`.

There are two sets, because the two kinds of agent load a machine differently:
  doers      run shell commands and tests, so they compete for the processor      low 5, middle 10, upper 16
  no tools   one-shots only wait on the model                         low 6, middle 16, upper 20
Those numbers are for one measured machine (a laptop with 16 logical processors and 32 GB), from 8,960 recorded
runs: a doer's shell call took about 10 seconds with one or two agents running, 14 to 15 with three to ten, 22 with
eleven to twenty and 48 above twenty, while reading and writing files did not slow at all. Above twenty side by
side, one start in forty got no answer; at twenty or fewer, none did. They are scaled to this machine's
processors, capped by free memory (about 300 MB an agent) and lowered when the probe shows throttling. On Linux,
where a container, control group or CPU affinity allows this process less than the machine has, the allowance is
used. On Windows and macOS such limits are not read: if one applies, choose a lower --jobs yourself.

Usage:
  calibrate.py                    print the reading and the three settings as JSON
  calibrate.py --volume middle    print only the number for that setting (for --jobs); add --kind no-tools for one-shots
                                  (at most 16, the most one launch takes; a note on stderr says when the setting is higher)
  calibrate.py --no-probe         skip the timed probe (about 6 seconds)
The plan's usage limit is not something this script can see: start at low on a new plan and widen from there.
"""
from __future__ import annotations

import argparse
import ctypes
import functools
import json
import multiprocessing as mp
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

EXAMPLE = {"logical_processors": 16, "doers": {"low": 5, "middle": 10, "upper": 16}, "no_tools": {"low": 6, "middle": 16, "upper": 20}}
PER_AGENT_MB = 300          # measured: about a third of a core and 300 MB for one agent
SPARE_MB = 2000             # memory left alone for everything else
LAUNCHER_LIMIT = 16         # --jobs goes to 16; above that, split the folders over two or more launches
PROBE_SECONDS = 1.5
START_WAIT_SECONDS = 30     # how long a probe worker waits for the others to come up before spinning anyway
WINDOWS_POOL_LIMIT = 60     # Windows waits on at most 63 handles at once, and the pool needs a few besides its workers
MEMINFO = PROC_MEMINFO = Path("/proc/meminfo")
OWN_GROUPS = Path("/proc/self/cgroup")
SYSFS = Path("/sys")
POWER_SUPPLY = SYSFS / "class/power_supply"
PLATFORM_PROFILE = SYSFS / "firmware/acpi/platform_profile"
# Compared at run time to see an override: building a Path fails while a test on Windows has os.name set to posix.
_DEFAULT_PATHS = {"meminfo": PROC_MEMINFO, "sysfs": SYSFS, "supplies": POWER_SUPPLY, "profile": PLATFORM_PROFILE}


def linux_memory(path: Path) -> tuple[int, int | None] | None:
    """Prefer memory available to applications, including reclaimable cache. A missing free figure stays None."""
    try:
        fields = {}
        for line in path.read_text(encoding="ascii").splitlines():
            name, _, rest = line.partition(":")
            if name in {"MemTotal", "MemAvailable", "MemFree"}:
                parts = rest.split()
                if len(parts) == 2 and parts[0].isdigit() and parts[1] == "kB":
                    fields[name] = int(parts[0])
        total = fields.get("MemTotal", 0)
        available = fields.get("MemAvailable", fields.get("MemFree"))
        if total > 0 and available is None:
            return total // 1024, None
        if total > 0 and 0 <= available <= total:
            return total // 1024, available // 1024
    except (OSError, ValueError):
        pass
    return None


def linux_power(root: Path, supplies_dir: Path | None = None, profile_file: Path | None = None) -> dict:
    """Read system power supplies and an explicit platform setting. A battery alone says nothing about saver.
    Both are found under root unless their own path is given."""
    def signal(path):
        try:
            return path.read_text(encoding="ascii").strip().lower()
        except (OSError, ValueError):
            return ""

    connected, charging, can_unplug = [], set(), False
    try:
        supplies = list((supplies_dir or root / "class/power_supply").iterdir())
    except OSError:
        supplies = []
    for device in supplies:
        if signal(device / "scope") == "device":
            continue
        kind = signal(device / "type")
        can_unplug = can_unplug or kind in ("battery", "mains")
        if kind == "battery":
            status = signal(device / "status")
            if status in ("charging", "discharging"):
                charging.add(status == "charging")
        elif kind in ("mains", "wireless") or kind.startswith("usb"):
            online = signal(device / "online")
            if online in ("0", "1"):
                connected.append(online == "1")
    if not can_unplug and not any(connected):
        connected = []      # idle USB or wireless ports on a machine with no battery say nothing about mains
    # A charger with no readable "online" file is missed above, so a battery that says charging outranks idle ports.
    mains = True if any(connected) else next(iter(charging)) if len(charging) == 1 else False if connected else None
    profile_path = profile_file or root / "firmware/acpi/platform_profile"
    profile = signal(profile_path)
    saver = {"low-power": True, "power-saver": True, "balanced": False, "balanced-performance": False,
             "performance": False}.get(profile)
    if profile == "quiet":      # the saver setting only where the firmware offers no low-power choice
        choices = signal(profile_path.with_name(profile_path.name + "_choices")).split()
        saver = True if choices and "low-power" not in choices else None
    return {"on_mains": mains, "battery_saver": saver}


def mac_free_mb(page: int, total: int) -> int | None:
    """Memory macOS can hand out, from vm_stat: free, inactive and speculative pages. None where it cannot be read."""
    try:
        text = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    pages = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name.startswith("Mach"):
            sizes = [w for w in rest.split() if w.isdigit()]
            page = int(sizes[0]) if sizes else page     # vm_stat counts in the page size it reports
        elif name in ("Pages free", "Pages inactive", "Pages speculative"):
            count = rest.strip().rstrip(".")
            if count.isdigit():
                pages[name] = int(count)
    if "Pages free" not in pages:
        return None
    avail = sum(pages.values()) * page // 2**20
    return avail if 0 <= avail <= total else None


def memory_mb() -> tuple[int | None, int | None]:
    """(total, available) memory in MB, or (None, None) where it cannot be read."""
    if os.name != "nt" or sys.platform.startswith("linux"):
        overridden = PROC_MEMINFO != _DEFAULT_PATHS["meminfo"]
        reading = linux_memory(PROC_MEMINFO if overridden else MEMINFO)
        if reading is not None:
            return reading
        if overridden:
            return None, None   # an overridden source must not be mixed with this machine's own figures
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong),
                        ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
        s = Status()
        s.length = ctypes.sizeof(Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)):
            return s.total // 2**20, s.avail // 2**20
        return None, None
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        total = os.sysconf("SC_PHYS_PAGES") * page // 2**20
        avail = os.sysconf("SC_AVPHYS_PAGES") * page // 2**20 if "SC_AVPHYS_PAGES" in os.sysconf_names else None
        if avail is None and sys.platform == "darwin":
            avail = mac_free_mb(page, total)
        return total, avail
    except (ValueError, OSError, AttributeError):
        return None, None


def group_limits() -> tuple[int | None, int | None]:
    """(processors, free memory in MB) left by Linux control groups, version 1 or 2, or None where nothing is limited.
    A limit on any parent group counts too. A container often sees its own group at the root."""
    def words(path):
        try:
            return path.read_text(encoding="utf-8").split()
        except (OSError, ValueError):
            return []

    def number(path):
        found = words(path)
        return int(found[0]) if found and found[0].isdigit() else None      # "max" and -1 mean no limit

    root = SYSFS / "fs/cgroup"
    folders = {root, root / "cpu", root / "memory"}
    try:
        lines = OWN_GROUPS.read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        lines = []
    for line in lines:
        names, _, own = line.partition(":")[2].partition(":")
        for name in names.split(","):
            if name in ("", "cpu", "memory"):       # version 2 has no name here
                folder = root / name
                for part in own.strip("/").split("/"):
                    folder = folder / part
                    folders.add(folder)
    processors, free = [], []
    for folder in folders:
        pair = words(folder / "cpu.max") or words(folder / "cpu.cfs_quota_us") + words(folder / "cpu.cfs_period_us")
        if len(pair) == 2 and all(p.isdigit() and int(p) > 0 for p in pair):
            processors.append(max(1, int(pair[0]) // int(pair[1])))
        for limit_name, used_name, cache_name in (("memory.max", "memory.current", "inactive_file"),
                                                  ("memory.limit_in_bytes", "memory.usage_in_bytes", "total_inactive_file")):
            limit, used = number(folder / limit_name), number(folder / used_name)
            if limit is None or used is None or limit >= 2**60:     # version 1 writes a huge number for no limit
                continue
            stat = words(folder / "memory.stat")
            cache = dict(zip(stat[::2], stat[1::2])).get(cache_name, "0")
            used = max(0, used - (int(cache) if cache.isdigit() else 0))    # file cache is given back when needed
            free.append(max(0, limit - used) // 2**20)
    return min(processors, default=None), min(free, default=None)


@functools.lru_cache(maxsize=None)      # --volume asks twice in one run
def mac_power() -> dict:
    """Read mains and Low Power Mode from pmset on macOS. Anything pmset does not say stays unknown."""
    def said(*args):
        done = subprocess.run(["/usr/bin/pmset", *args], capture_output=True, text=True, timeout=5)
        return done.stdout.lower() if done.returncode == 0 else ""

    mains = saver = None
    try:
        source = said("-g", "batt").partition("\n")[0]
        mains = True if "'ac power'" in source else False if "'battery power'" in source else None
        for line in said("-g").splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0] in ("lowpowermode", "powermode") and parts[1] in ("0", "1", "2"):
                saver = bool(saver) or parts[1] == "1"      # powermode: 0 automatic, 1 low power, 2 high power
    except (OSError, ValueError, subprocess.SubprocessError):
        pass        # a missing or hanging pmset is not asked again
    return {"on_mains": mains, "battery_saver": saver}


def power() -> dict:
    """Read power and saver signals on Linux, macOS and Windows. Missing signals stay unknown."""
    if os.name != "nt" or sys.platform.startswith("linux"):
        own_paths = {}
        if POWER_SUPPLY != _DEFAULT_PATHS["supplies"]:
            own_paths["supplies_dir"] = POWER_SUPPLY
        if PLATFORM_PROFILE != _DEFAULT_PATHS["profile"]:
            own_paths["profile_file"] = PLATFORM_PROFILE
        if sys.platform == "darwin" and not own_paths and SYSFS == _DEFAULT_PATHS["sysfs"]:
            return mac_power()      # an overridden source must not be mixed with this machine's own signals
        return linux_power(SYSFS, **own_paths)

    class Status(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_byte), ("saver", ctypes.c_byte),
                    ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
    s = Status()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return {"on_mains": None, "battery_saver": None}
    return {"on_mains": {0: False, 1: True}.get(s.ac), "battery_saver": bool(s.saver)}


def _spin(seconds: float) -> int:
    end, n, x = time.perf_counter() + seconds, 0, 1
    while time.perf_counter() < end:
        for _ in range(2000):
            x = (x * 1103515245 + 12345) % 2147483648
        n += 1
    return n


_START = None       # in a probe worker: the barrier every worker waits at


def _together(barrier) -> None:
    global _START
    _START = barrier


def _spin_together(seconds: float) -> tuple[int, bool]:
    """Spin once every worker is up, and say whether they all were. Workers start one after another, and without
    the wait an early one would finish and take a second task while the late ones were still starting."""
    together = True
    try:
        _START.wait(START_WAIT_SECONDS)
    except threading.BrokenBarrierError:
        together = False    # a worker never came up: measure anyway, the pool must not hang
    return _spin(seconds), together


def probe(cores: int) -> dict:
    """Work done by one busy core, then by every core at once. On a healthy machine the total rises with the core
    count; on a throttled one (battery saver, heat, slow efficiency cores) each core does far less when all are busy."""
    alone = _spin(PROBE_SECONDS)
    workers = min(cores, WINDOWS_POOL_LIMIT) if os.name == "nt" else cores
    with mp.Pool(workers, _together, (mp.Barrier(workers),)) as pool:
        spins = pool.map(_spin_together, [PROBE_SECONDS] * workers)
    scale = sum(n for n, _ in spins) / max(alone, 1)
    out = {"speed_up_with_all_cores": round(scale, 1), "share_kept_per_core": round(scale / workers, 2)}
    if not all(together for _, together in spins):
        out["started_together"] = False     # only said when the figures are in doubt
    return out


def launches(agents: int) -> str:
    """How many launches it takes to run this many agents at once, in words for a note."""
    count = -(-agents // LAUNCHER_LIMIT)
    return "two launches" if count == 2 else f"{count} launches"


def settings(cores: int, avail_mb: int | None, share_kept: float | None, saver: bool | None, kind: str = "doers") -> tuple[dict, list[str]]:
    """The three settings for this machine and this kind of agent, and the reasons any were lowered."""
    notes, factor = [], cores / EXAMPLE["logical_processors"]
    out = {k: max(1, round(EXAMPLE[kind][k] * factor)) for k in ("low", "middle", "upper")}
    if saver:
        out = {k: max(1, v // 2) for k, v in out.items()}
        notes.append("Battery saver is on: every setting is halved, and timings taken now will be slower than normal.")
    elif share_kept is not None and share_kept < 0.35:
        out = {k: max(1, round(v * 0.6)) for k, v in out.items()}
        notes.append(f"With every core busy each one kept only {share_kept:.0%} of its speed: the settings are lowered by 40%.")
    if avail_mb is not None:
        cap = max(1, (avail_mb - SPARE_MB) // PER_AGENT_MB)
        if avail_mb - SPARE_MB < PER_AGENT_MB:      # 1 is the floor here, not something memory allows
            notes.append(f"Free memory ({avail_mb} MB) is below the {SPARE_MB} MB kept spare plus {PER_AGENT_MB} MB for one agent: "
                         "every setting is 1, the floor, and even that takes from the spare.")
            out = {k: 1 for k in out}
        elif cap < out["upper"]:
            notes.append(f"Free memory allows about {cap} agents at once ({PER_AGENT_MB} MB each, {SPARE_MB} MB left spare).")
            out = {k: min(v, cap) for k, v in out.items()}
    out["low"] = min(out["low"], out["middle"])
    out["middle"] = min(out["middle"], out["upper"])
    over = [f"{k} ({v}) over {launches(v)}" for k, v in out.items() if v > LAUNCHER_LIMIT]
    if over:
        notes.append(f"One launch runs at most {LAUNCHER_LIMIT} at once. For {kind.replace('_', '-')}, split the folders: {', '.join(over)}.")
    return out, notes


def reading(run_probe: bool = True) -> dict:
    cores = os.cpu_count() or 2
    total, avail = memory_mb()
    group_cores, group_free = group_limits()
    usable = min(cores, group_cores or cores)
    if hasattr(os, "sched_getaffinity"):    # Linux only: taskset or a cpuset
        usable = min(usable, len(os.sched_getaffinity(0)))
    room = min((mb for mb in (avail, group_free) if mb is not None), default=None)
    pw = power()
    probe_failed = False
    try:
        pr = probe(usable) if run_probe else None
    except (OSError, ImportError, RuntimeError):      # no sem_open or /dev/shm, or no new process or thread allowed here
        pr, probe_failed = None, True
    share = pr["share_kept_per_core"] if pr else None
    chosen, notes = settings(usable, room, share, pw["battery_saver"])
    quiet, more = settings(usable, room, share, pw["battery_saver"], "no_tools")
    notes += [n for n in more if n not in notes]
    if pr and pr.get("started_together") is False:
        notes.append(f"The probe's workers did not all start together within {START_WAIT_SECONDS} seconds: "
                     "the share each core kept may read too high, so throttling may be missed.")
    if probe_failed:
        notes.append("The timed probe could not run here (no process pool could be started): throttling is not measured.")
    if usable < cores:
        notes.append(f"This process may use only {usable} of the machine's {cores} logical processors: the settings are scaled to {usable}.")
    if room != avail:
        notes.append(f"A control group limit leaves this process {room} MB of memory: the settings use that figure.")
    signals = (("free memory", room), ("mains or battery", pw["on_mains"]), ("battery saver", pw["battery_saver"]))
    missing = [name for name, value in signals if value is None]
    if missing:
        notes.append(f"Not measured on this machine: {', '.join(missing)}")
    if pw["on_mains"] is False:
        notes.append("Running on battery: plug in before a long wave.")
    notes.append("The plan's usage limit is not measured here: start at low on a new plan and widen while the wave runs.")
    return {"machine": {"logical_processors": cores, "memory_mb": total, "memory_free_mb": avail, **pw}, "probe": pr,
            "agents_at_once": chosen, "no_tools_at_once": quiet, "notes": notes,
            "example": "Scaled from one laptop with {} logical processors: doers {}, {} and {} at once; one-shots {}, {} and {}."
                       .format(EXAMPLE["logical_processors"], *(EXAMPLE[kind][k] for kind in ("doers", "no_tools")
                                                                for k in ("low", "middle", "upper")))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--volume", choices=("low", "middle", "upper"), help="Print only this setting's number")
    ap.add_argument("--kind", choices=("doers", "no-tools"), default="doers", help="Which kind of agent --volume is for (default doers)")
    ap.add_argument("--no-probe", action="store_true", help="Skip the timed probe")
    a = ap.parse_args(argv)
    # With battery saver on the probe cannot change a setting, and --volume does not print its figures.
    r = reading(not a.no_probe and not (a.volume and power()["battery_saver"]))
    if a.volume:
        chosen = r["agents_at_once" if a.kind == "doers" else "no_tools_at_once"]
        agents = chosen[a.volume]
        print(min(agents, LAUNCHER_LIMIT))   # every launcher refuses --jobs above LAUNCHER_LIMIT
        for note in r.get("notes", ()):
            if note.startswith("Free memory (") and " is below " in note:   # the number alone hides that 1 is the floor
                print(note, file=sys.stderr)
        if agents > LAUNCHER_LIMIT:
            print(f"The {a.volume} setting for {a.kind} is {agents}, but one launch runs at most {LAUNCHER_LIMIT} at once: "
                  f"split the folders over {launches(agents)}, with their --jobs adding up to {agents}.", file=sys.stderr)
    else:
        print(json.dumps(r, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
