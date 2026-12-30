"""Tests for calibrate.py. Offline."""
import importlib.util
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import calibrate as cal

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


def test_the_measured_machine_gets_its_own_numbers_back():
    got, notes = cal.settings(16, 14_000, 0.6, False)
    assert got == {"low": 5, "middle": 10, "upper": 16}
    quiet, notes = cal.settings(16, 14_000, 0.6, False, "no_tools")
    assert quiet == {"low": 6, "middle": 16, "upper": 20}
    assert any("two launches" in n for n in notes)


def test_settings_scale_with_the_processor_count():
    assert cal.settings(8, 32_000, 0.8, False)[0] == {"low": 2, "middle": 5, "upper": 8}
    assert cal.settings(32, 64_000, 0.8, False, "no_tools")[0] == {"low": 12, "middle": 32, "upper": 40}


def test_a_tiny_machine_still_gets_one_agent():
    got, _ = cal.settings(1, 8_000, 0.9, False)
    assert got["low"] >= 1 and got["low"] <= got["middle"] <= got["upper"]


def test_free_memory_caps_every_setting():
    got, notes = cal.settings(16, 3_500, 0.6, False, "no_tools")      # (3500 - 2000) / 300 = 5 agents
    assert got == {"low": 5, "middle": 5, "upper": 5}
    assert any("Free memory allows about 5" in n for n in notes)


def test_battery_saver_halves_the_settings_and_says_so():
    got, notes = cal.settings(16, 14_000, 0.6, True)
    assert got == {"low": 2, "middle": 5, "upper": 8}
    assert any("Battery saver is on" in n for n in notes)


def test_a_throttled_processor_lowers_the_settings():
    got, notes = cal.settings(16, 14_000, 0.2, False)
    assert got == {"low": 3, "middle": 6, "upper": 10}
    assert any("kept only 20%" in n for n in notes)


def test_unknown_memory_and_no_probe_change_nothing():
    assert cal.settings(16, None, None, None)[0] == {"low": 5, "middle": 10, "upper": 16}


def test_volume_prints_one_number(monkeypatch, capsys):
    monkeypatch.setattr(cal, "reading", lambda run_probe=True: {"agents_at_once": {"low": 5, "middle": 10, "upper": 16},
                                                                "no_tools_at_once": {"low": 6, "middle": 20, "upper": 27}})
    assert cal.main(["--volume", "middle"]) == 0
    assert capsys.readouterr().out.strip() == "10"
    cal.main(["--volume", "middle", "--kind", "no-tools"])
    assert capsys.readouterr().out.strip() == "16"        # one launch runs at most 16
    cal.main(["--volume", "upper", "--kind", "no-tools"])
    assert capsys.readouterr().out.strip() == "16"        # printed 27, which every launcher refused as --jobs


def test_full_reading_is_json_with_the_three_settings(monkeypatch, capsys):
    monkeypatch.setattr(cal, "probe", lambda cores: {"speed_up_with_all_cores": 8.0, "share_kept_per_core": 0.5})
    # A fixed machine, so this PC's processors, memory and power state decide nothing here.
    monkeypatch.setattr(cal.os, "cpu_count", lambda: 16)
    monkeypatch.delattr(cal.os, "sched_getaffinity", raising=False)
    monkeypatch.setattr(cal, "memory_mb", lambda: (16_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    assert cal.main([]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["agents_at_once"] == {"low": 5, "middle": 10, "upper": 16}
    assert got["no_tools_at_once"] == {"low": 6, "middle": 16, "upper": 20}
    assert got["machine"] == {"logical_processors": 16, "memory_mb": 16_000, "memory_free_mb": 14_000,
                              "on_mains": True, "battery_saver": False}
    assert "usage limit" in got["notes"][-1]


def write_signal(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="ascii")


def test_linux_memavailable_beats_memfree_and_drives_settings(tmp_path, monkeypatch):
    write_signal(tmp_path, "meminfo", "MemTotal: 16777216 kB\nMemFree: 512 kB\nMemAvailable: 3584000 kB")
    monkeypatch.setattr(cal, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(cal, "MEMINFO", tmp_path / "meminfo")
    monkeypatch.setattr(cal, "SYSFS", tmp_path)
    monkeypatch.setattr(cal.os, "cpu_count", lambda: 16)
    monkeypatch.delattr(cal.os, "sched_getaffinity", raising=False)    # this machine's own processors decide nothing here
    result = cal.reading(run_probe=False)
    assert result["machine"]["memory_mb"] == 16384
    assert result["machine"]["memory_free_mb"] == 3500
    assert result["agents_at_once"]["upper"] == 5
    assert result["machine"]["on_mains"] is None


def test_linux_old_or_broken_meminfo(tmp_path):
    write_signal(tmp_path, "meminfo", "MemTotal: 4194304 kB\nMemFree: 1024000 kB")
    assert cal.linux_memory(tmp_path / "meminfo") == (4096, 1000)
    write_signal(tmp_path, "meminfo", "MemTotal: invalid\nMemAvailable: -1 kB")
    assert cal.linux_memory(tmp_path / "meminfo") is None
    assert cal.linux_memory(tmp_path / "absent") is None


def test_linux_power_multiple_supplies_and_saver(tmp_path, monkeypatch):
    monkeypatch.setattr(cal, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(cal, "SYSFS", tmp_path)
    supply = tmp_path / "class/power_supply"
    write_signal(supply, "AC0/type", "Mains")
    write_signal(supply, "AC0/online", "0")
    write_signal(supply, "BAT0/type", "Battery")
    write_signal(supply, "BAT0/status", "Discharging")
    write_signal(tmp_path, "firmware/acpi/platform_profile", "low-power")
    assert cal.power() == {"on_mains": False, "battery_saver": True}
    write_signal(supply, "USB1/type", "USB_PD")
    write_signal(supply, "USB1/online", "1")
    write_signal(tmp_path, "firmware/acpi/platform_profile", "balanced")
    assert cal.power() == {"on_mains": True, "battery_saver": False}


def test_linux_power_fallback_unknown_and_peripherals(tmp_path):
    supply = tmp_path / "class/power_supply"
    write_signal(supply, "mouse/type", "Battery")
    write_signal(supply, "mouse/scope", "Device")
    write_signal(supply, "mouse/status", "Discharging")
    write_signal(tmp_path, "firmware/acpi/platform_profile", "vendor-specific")
    assert cal.linux_power(tmp_path) == {"on_mains": None, "battery_saver": None}
    write_signal(supply, "BAT0/type", "Battery")
    write_signal(supply, "BAT0/status", "Charging")
    assert cal.linux_power(tmp_path)["on_mains"] is True
    write_signal(supply, "BAT0/status", "Discharging")
    assert cal.linux_power(tmp_path) == {"on_mains": False, "battery_saver": None}


def test_idle_usb_ports_without_a_battery_are_not_battery_power(tmp_path, monkeypatch):
    def supply(root, name, **fields):
        device = root / "class" / "power_supply" / name
        device.mkdir(parents=True)
        for field, value in fields.items():
            (device / field).write_text(value + "\n", encoding="ascii")

    laptop = tmp_path / "laptop"
    supply(laptop, "port0", type="USB", online="0")
    supply(laptop, "BAT0", type="Battery", status="Discharging")
    assert cal.linux_power(laptop)["on_mains"] is False

    adapter = tmp_path / "adapter"
    supply(adapter, "AC", type="Mains", online="0")
    assert cal.linux_power(adapter)["on_mains"] is False

    powered = tmp_path / "powered"
    supply(powered, "port0", type="USB", online="1")
    assert cal.linux_power(powered)["on_mains"] is True

    desktop = tmp_path / "desktop"
    supply(desktop, "port0", type="USB", online="0")
    supply(desktop, "port1", type="USB", online="0")
    monkeypatch.setattr(cal, "power", lambda: cal.linux_power(desktop))
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 16_000))
    result = cal.reading(run_probe=False)
    assert result["machine"]["on_mains"] is None
    assert not any("Running on battery" in note for note in result["notes"])


# Offline test for the calibrate.py probe on Windows machines with many processors. No process starts.
def test_probe_stays_under_the_windows_handle_limit(monkeypatch):
    started = []

    class FakePool:
        def __init__(self, workers, initializer=None, initargs=()):
            self.workers = workers
            if initializer:
                initializer(*initargs)
            started.append(workers)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def map(self, func, items):
            assert len(items) == self.workers
            return [func(item) for item in items]

    monkeypatch.setattr(cal, "mp", SimpleNamespace(Pool=FakePool, Barrier=lambda parties: SimpleNamespace(wait=lambda timeout=None: 0)))
    monkeypatch.setattr(cal, "_spin", lambda seconds: 100)

    # Replace the module's own reference, so the real os.name stays as it is for pytest and pathlib.
    monkeypatch.setattr(cal, "os", SimpleNamespace(name="nt"))
    for cores in (16, 64, 128):
        got = cal.probe(cores)
        assert started[-1] <= 61, f"{started[-1]} workers exceed the Windows wait limit"
        assert got["share_kept_per_core"] == 1.0
    assert started[0] == 16

    monkeypatch.setattr(cal, "os", SimpleNamespace(name="posix"))
    assert cal.probe(128)["share_kept_per_core"] == 1.0
    assert started[-1] == 128


def test_each_unmeasured_reading_is_named(monkeypatch):
    # A real cgroup can supply free memory even when the simulated host cannot.
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    prefix = "Not measured on this machine: "
    cases = [
        (14_000, None, None, [prefix + "mains or battery, battery saver"]),
        (None, True, False, [prefix + "free memory"]),
        (14_000, True, None, [prefix + "battery saver"]),
        (14_000, None, False, [prefix + "mains or battery"]),
        (None, None, None, [prefix + "free memory, mains or battery, battery saver"]),
        (14_000, False, False, []),
    ]
    for avail, mains, saver, expected in cases:
        monkeypatch.setattr(cal, "memory_mb", lambda avail=avail: (32_000, avail))
        monkeypatch.setattr(cal, "power", lambda mains=mains, saver=saver: {"on_mains": mains, "battery_saver": saver})
        notes = cal.reading(run_probe=False)["notes"]
        assert [n for n in notes if n.startswith(prefix)] == expected


MB = 2**20


def test_settings_follow_the_process_allowance(tmp_path, monkeypatch, capsys):
    probed = []

    def fake_probe(cores):
        probed.append(cores)
        return {"speed_up_with_all_cores": float(cores), "share_kept_per_core": 1.0}

    def machine(name, files, allowed=64, saver=False):
        probed.clear()
        root = tmp_path / name
        root.mkdir()
        for path, text in files.items():
            file = root / "fs/cgroup" / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
        (root / "own").write_text("0::/job/step\n4:cpu,cpuacct:/job\n5:memory:/job\n")
        monkeypatch.setattr(cal, "SYSFS", root)
        monkeypatch.setattr(cal, "OWN_GROUPS", root / "own", raising=False)
        monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": saver})
        if allowed is None:
            monkeypatch.delattr(cal.os, "sched_getaffinity", raising=False)
        else:
            monkeypatch.setattr(cal.os, "sched_getaffinity", lambda pid: set(range(allowed)), raising=False)

    monkeypatch.setattr(cal.os, "cpu_count", lambda: 64)
    monkeypatch.setattr(cal, "memory_mb", lambda: (256_000, 200_000))
    monkeypatch.setattr(cal, "probe", fake_probe)

    v1 = {"cpu/job/cpu.cfs_quota_us": "200000\n", "cpu/job/cpu.cfs_period_us": "100000\n"}
    for name, files, allowed in (("v2", {"cpu.max": "200000 100000\n"}, 64), ("v1", v1, None), ("affinity", {}, 2)):
        machine(name, files, allowed)
        got = cal.reading()
        assert probed == [2], name
        assert got["agents_at_once"] == {"low": 1, "middle": 1, "upper": 2}
        assert got["machine"]["logical_processors"] == 64
        assert any("only 2 of the machine's 64" in n for n in got["notes"])

    machine("no_limit", {"cpu.max": "max 100000\n", "memory.max": "max\n", "memory.current": "5\n"}, None)
    assert cal.reading()["agents_at_once"] == {"low": 20, "middle": 40, "upper": 64}
    assert probed == [64]

    machine("memory", {"job/memory.max": f"{3500 * MB}\n", "job/memory.current": f"{1000 * MB}\n",
                       "job/memory.stat": f"anon 1\ninactive_file {400 * MB}\n"})
    got = cal.reading()      # 3500 - (1000 - 400) = 2900 MB, room for 3 agents
    assert got["agents_at_once"] == {"low": 3, "middle": 3, "upper": 3}
    assert got["machine"]["memory_free_mb"] == 200_000

    machine("saver", {}, saver=True)
    assert cal.main(["--volume", "low"]) == 0
    assert capsys.readouterr().out.strip() == "10" and probed == []
    assert cal.main([]) == 0 and probed == [64]


@pytest.mark.parametrize("error", [OSError(38, "Function not implemented"), ImportError("no working sem_open")])
def test_probe_without_a_pool_still_prints_settings(monkeypatch, capsys, error):
    def no_pool(*args, **kwargs):
        raise error

    monkeypatch.setattr(cal.mp, "Pool", no_pool)
    monkeypatch.setattr(cal, "PROBE_SECONDS", 0.01)
    monkeypatch.setattr(cal.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})

    r = cal.reading(True)
    assert r["probe"] is None
    assert any("probe could not run" in n for n in r["notes"])
    assert r["agents_at_once"]["low"] >= 1

    capsys.readouterr()
    assert cal.main(["--volume", "middle"]) == 0
    assert capsys.readouterr().out.strip().isdigit()


def test_launcher_notes_match_every_setting(monkeypatch, capsys):
    def run(cores, *args):
        monkeypatch.setattr(cal.os, "cpu_count", lambda: cores)
        monkeypatch.setattr(cal.os, "sched_getaffinity", lambda pid: set(range(cores)), raising=False)
        assert cal.main(["--no-probe", *args]) == 0
        return capsys.readouterr()

    def launcher_notes(cores):
        notes = json.loads(run(cores).out)["notes"]
        return [n for n in notes if n.startswith("One launch runs at most")]

    monkeypatch.setattr(cal, "memory_mb", lambda: (64_000, 64_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})

    start = "One launch runs at most 16 at once. For "
    assert launcher_notes(32) == [
        start + "doers, split the folders: middle (20) over two launches, upper (32) over two launches.",
        start + "no-tools, split the folders: middle (32) over two launches, upper (40) over 3 launches.",
    ]
    assert launcher_notes(64) == [
        start + "doers, split the folders: low (20) over two launches, middle (40) over 3 launches, upper (64) over 4 launches.",
        start + "no-tools, split the folders: low (24) over two launches, middle (64) over 4 launches, upper (80) over 5 launches.",
    ]
    assert launcher_notes(16) == [start + "no-tools, split the folders: upper (20) over two launches."]
    assert launcher_notes(8) == []

    # --volume still prints a number the launchers accept, and says on stderr when the setting is higher.
    got = run(16, "--volume", "upper", "--kind", "no-tools")
    assert got.out == "16\n"
    assert "upper setting for no-tools is 20" in got.err and "two launches" in got.err
    got = run(16, "--volume", "upper")
    assert (got.out, got.err) == ("16\n", "")


def test_help_limits_the_allowance_claim_to_linux(capsys):
    with pytest.raises(SystemExit) as stopped:
        cal.main(["--help"])
    assert stopped.value.code == 0
    sentences = " ".join(capsys.readouterr().out.split()).split(". ")

    claims = [s for s in sentences if "CPU affinity" in s]
    assert len(claims) == 1
    assert claims[0].startswith("On Linux,"), "the allowance is read on Linux only, but the help does not say so"
    assert any("Windows and macOS" in s and "not read" in s for s in sentences)


def _sysfs(base, name, profile, choices):
    root = base / name
    acpi = root / "firmware" / "acpi"
    acpi.mkdir(parents=True)
    (acpi / "platform_profile").write_text(profile + "\n", encoding="ascii")
    if choices:
        (acpi / "platform_profile_choices").write_text(choices + "\n", encoding="ascii")
    return root


def test_kernel_profiles_quiet_and_balanced_performance(tmp_path):
    # Firmware with no low-power choice: Power Saver is written as "quiet".
    root = _sysfs(tmp_path, "a", "quiet", "quiet balanced performance")
    assert cal.linux_power(root)["battery_saver"] is True
    # The same through an explicit profile path.
    own = root / "firmware" / "acpi" / "platform_profile"
    assert cal.linux_power(tmp_path / "nowhere", profile_file=own)["battery_saver"] is True
    # balanced-performance is a measured "not saver", not an unknown.
    root = _sysfs(tmp_path, "b", "balanced-performance", "low-power balanced balanced-performance performance")
    assert cal.linux_power(root)["battery_saver"] is False
    # Where low-power exists, quiet is not the saver setting: it stays unknown.
    root = _sysfs(tmp_path, "c", "quiet", "low-power quiet balanced performance")
    assert cal.linux_power(root)["battery_saver"] is None
    # Without a readable choices file, quiet stays unknown too.
    root = _sysfs(tmp_path, "d", "quiet", "")
    assert cal.linux_power(root)["battery_saver"] is None
    # Known values are unchanged.
    root = _sysfs(tmp_path, "e", "low-power", "low-power balanced performance")
    assert cal.linux_power(root)["battery_saver"] is True
    root = _sysfs(tmp_path, "f", "balanced", "quiet balanced performance")
    assert cal.linux_power(root)["battery_saver"] is False


VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               20000.
Pages active:                            150000.
Pages inactive:                           60000.
Pages speculative:                        16000.
Pages wired down:                         90000.
"""


def test_macos_free_memory_is_read_and_caps_settings(monkeypatch):
    names = {"SC_PAGE_SIZE": 16384, "SC_PHYS_PAGES": 524288}      # 8 GB, and no SC_AVPHYS_PAGES, as on macOS
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(stdout=VM_STAT, stderr="", returncode=0)

    with monkeypatch.context() as m:
        m.setattr(cal, "linux_memory", lambda path: None)          # no /proc/meminfo on macOS
        m.setattr(subprocess, "run", fake_run)
        m.setattr(os, "sysconf", lambda name: names[name], raising=False)
        m.setattr(os, "sysconf_names", names, raising=False)
        m.setattr(sys, "platform", "darwin")
        m.setattr(os, "name", "posix")
        total, avail = cal.memory_mb()

    assert total == 8192
    # (20000 + 60000 + 16000) pages * 16384 bytes = 1500 MB
    assert avail == 1500, f"free memory was not measured on macOS: {avail!r}"
    assert calls and "vm_stat" in calls[0][0]
    got, notes = cal.settings(8, avail, None, False)
    assert got == {"low": 1, "middle": 1, "upper": 1}
    assert any("Free memory (1500 MB) is below" in n for n in notes)


BATTERY, AC = "Now drawing from 'Battery Power'\n", "Now drawing from 'AC Power'\n"
LOW, OLD = "Currently in use:\n standby 1\n lowpowermode         1\n", "Currently in use:\n standby 1\n"


def on_mac(monkeypatch, batt, modes, act, **paths):
    """Run act(calibrate) as a Mac would. Results are checked after os.name is restored, as pytest needs it."""
    spec = importlib.util.spec_from_file_location("calibrate", (SCRIPTS / "calibrate.py"))
    cal = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cal)
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        said = batt if cmd[-1] == "batt" else modes
        if isinstance(said, Exception):
            raise said
        text, code = said if isinstance(said, tuple) else (said, 0)
        return SimpleNamespace(stdout=text, stderr="", returncode=code)

    with monkeypatch.context() as m:
        for name, value in {"memory_mb": lambda: (16_000, 14_000), "group_limits": lambda: (None, None),
                            "probe": lambda cores: {"share_kept_per_core": 1.0}, **paths}.items():
            m.setattr(cal, name, value)
        m.setattr(os, "cpu_count", lambda: 16)
        m.delattr(os, "sched_getaffinity", raising=False)
        m.setattr(subprocess, "run", fake_run)
        m.setattr(sys, "platform", "darwin")
        m.setattr(os, "name", "posix")
        return act(cal), len(calls)


def test_macos_power_signals_lower_the_settings(monkeypatch, tmp_path, capsys):
    _, calls = on_mac(monkeypatch, BATTERY, LOW, lambda cal: cal.main(["--volume", "middle"]))
    assert capsys.readouterr().out.strip() == "5"        # halved from 10
    assert calls <= 2
    notes = on_mac(monkeypatch, BATTERY, LOW, lambda cal: cal.reading(False))[0]["notes"]
    assert any("Running on battery" in n for n in notes) and any("Battery saver is on" in n for n in notes)

    hung = subprocess.TimeoutExpired("pmset", 5)
    for batt, modes, mains, saver in (
            (AC, LOW.replace("1\n", "0\n"), True, False), (AC, OLD, True, None), (BATTERY, " powermode 2\n", False, False),
            (BATTERY, " powermode 1\n", False, True), (FileNotFoundError(), LOW, None, None), (hung, LOW, None, None),
            (AC, hung, True, None), ((AC, 1), (LOW, 1), None, None)):
        got, _ = on_mac(monkeypatch, batt, modes, lambda cal: cal.power())
        assert got == {"on_mains": mains, "battery_saver": saver}, (batt, modes)

    supplies, profile = tmp_path / "class/power_supply", tmp_path / "firmware/acpi/platform_profile"
    for file, text in ((supplies / "AC/type", "Mains"), (supplies / "AC/online", "1"), (profile, "balanced")):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="ascii")
    for paths, key, value in (({"SYSFS": tmp_path}, "on_mains", True), ({"POWER_SUPPLY": supplies}, "on_mains", True),
                              ({"PLATFORM_PROFILE": profile}, "battery_saver", False)):
        got, calls = on_mac(monkeypatch, BATTERY, LOW, lambda cal: cal.power(), **paths)
        assert got[key] is value and calls == 0, paths


class StaggeredPool:
    """Model of a spawn-start pool: worker i is ready only after i * LAG seconds, and a free worker takes the next task."""
    LAG = 0.3

    def __init__(self, workers, initializer=None, initargs=()):
        self.workers, self.initializer, self.initargs = workers, initializer, initargs

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, func, items):
        tasks, results = queue.Queue(), []
        for item in items:
            tasks.put(item)

        def worker(index):
            time.sleep(index * self.LAG)
            if self.initializer:
                self.initializer(*self.initargs)
            while True:
                try:
                    item = tasks.get_nowait()
                except queue.Empty:
                    return
                results.append(func(item))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(self.workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        return results


def test_staggered_workers_spin_in_windows_that_do_not_overlap(monkeypatch):
    windows = []

    def fake_spin(seconds):
        start = time.perf_counter()
        time.sleep(seconds)
        windows.append((threading.get_ident(), start, time.perf_counter()))
        return 100

    monkeypatch.setattr(cal, "mp", SimpleNamespace(Pool=StaggeredPool, Barrier=threading.Barrier))
    monkeypatch.setattr(cal, "_spin", fake_spin)
    monkeypatch.setattr(cal, "PROBE_SECONDS", 0.2)
    got = cal.probe(3)
    together = windows[1:]      # the first window is the single core measured alone
    assert len(together) == 3 and got["share_kept_per_core"] == 1.0
    assert len({who for who, _, _ in together}) == 3, "one early worker took more than one task"
    assert max(start for _, start, _ in together) < min(end for _, _, end in together), "the busy windows did not overlap"


def test_a_real_pool_still_gives_a_reading(monkeypatch):
    monkeypatch.setattr(cal, "PROBE_SECONDS", 0.05)
    got = cal.probe(2)      # two real Python workers: the start signal must reach them however they are started
    assert got["speed_up_with_all_cores"] > 0 and got["share_kept_per_core"] > 0


def test_memory_below_the_reserve_is_reported_as_spare_left():
    for kind in ("doers", "no_tools"):
        got, notes = cal.settings(16, 900, None, False, kind)
        assert got == {"low": 1, "middle": 1, "upper": 1}
        assert not any("left spare" in n for n in notes), notes
        assert any("900 MB" in n and "below" in n and "floor" in n for n in notes), notes
    # One processor already gives 1 everywhere: the shortage is still said.
    got, notes = cal.settings(1, 2_100, None, False)
    assert got["upper"] == 1 and any("below" in n and "floor" in n for n in notes), notes
    # Enough for one agent beside the reserve: the plain cap note stays, and nothing claims a shortage.
    got, notes = cal.settings(16, 2_300, None, False)
    assert got["upper"] == 1 and any("left spare" in n for n in notes) and not any("floor" in n for n in notes)
    assert cal.settings(16, 14_000, None, False)[1] == []


def test_example_sentence_ignores_a_retuned_example(monkeypatch):
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    assert cal.reading(False)["example"] == ("Scaled from one laptop with 16 logical processors: "
                                             "doers 5, 10 and 16 at once; one-shots 6, 16 and 20.")
    monkeypatch.setattr(cal, "EXAMPLE", {"logical_processors": 24, "doers": {"low": 7, "middle": 11, "upper": 13},
                                         "no_tools": {"low": 9, "middle": 17, "upper": 19}})
    assert cal.reading(False)["example"] == ("Scaled from one laptop with 24 logical processors: "
                                             "doers 7, 11 and 13 at once; one-shots 9, 17 and 19.")


def supply(root, name, **signals):
    for file, text in signals.items():
        path = root / "class/power_supply" / name / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="ascii")


def test_idle_port_hides_a_charging_battery(tmp_path, monkeypatch):
    laptop = tmp_path / "laptop"
    supply(laptop, "ADP1", type="Mains")                    # the real charger: no readable "online" file
    supply(laptop, "port0", type="USB", online="0")
    supply(laptop, "BAT0", type="Battery", status="Charging")
    got = cal.linux_power(laptop)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: got)
    notes = cal.reading(False)["notes"]
    assert got["on_mains"] is True
    assert not any("Running on battery" in n or "mains or battery" in n for n in notes), notes


def test_offline_ports_still_mean_battery_when_no_battery_says_charging(tmp_path):
    for name, status in (("discharging", {"status": "Discharging"}), ("full", {"status": "Full"}), ("silent", {})):
        root = tmp_path / name
        supply(root, "AC", type="Mains", online="0")
        supply(root, "BAT0", type="Battery", **status)
        assert cal.linux_power(root)["on_mains"] is False, name
    two = tmp_path / "two"      # two batteries that disagree settle nothing: the offline port decides
    supply(two, "port0", type="USB", online="0")
    supply(two, "BAT0", type="Battery", status="Charging")
    supply(two, "BAT1", type="Battery", status="Discharging")
    assert cal.linux_power(two)["on_mains"] is False
    plugged = tmp_path / "plugged"      # an online port wins over a battery that is still draining
    supply(plugged, "AC", type="Mains", online="1")
    supply(plugged, "BAT0", type="Battery", status="Discharging")
    assert cal.linux_power(plugged)["on_mains"] is True
    assert cal.linux_power(tmp_path / "nothing")["on_mains"] is None


class LatePool:
    """A pool whose workers never all arrive: every wait at the start line ends in a broken barrier."""

    def __init__(self, workers, initializer=None, initargs=()):
        if initializer:
            initializer(*initargs)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, func, items):
        return [func(item) for item in items]


def late_barrier(parties):
    def wait(timeout=None):
        raise threading.BrokenBarrierError
    return SimpleNamespace(wait=wait)


def test_a_broken_start_line_is_not_reported(monkeypatch):
    monkeypatch.setattr(cal, "mp", SimpleNamespace(Pool=LatePool, Barrier=late_barrier))
    monkeypatch.setattr(cal, "_spin", lambda seconds: 100)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    got = cal.probe(4)
    notes = cal.reading(True)["notes"]
    assert got["share_kept_per_core"] == 1.0 and got.get("started_together") is False
    assert any("did not all start together" in n for n in notes), notes


def test_workers_that_start_together_add_no_key_and_no_note(monkeypatch):
    monkeypatch.setattr(cal, "mp", SimpleNamespace(Pool=LatePool, Barrier=lambda parties: SimpleNamespace(wait=lambda timeout=None: 0)))
    monkeypatch.setattr(cal, "_spin", lambda seconds: 100)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    assert cal.probe(4) == {"speed_up_with_all_cores": 4.0, "share_kept_per_core": 1.0}
    assert not any("start together" in n for n in cal.reading(True)["notes"])


def test_volume_prints_the_floor_without_a_word(monkeypatch, capsys):
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    monkeypatch.setattr(cal, "memory_mb", lambda: (8_000, 900))
    assert cal.main(["--volume", "middle", "--no-probe"]) == 0
    said = capsys.readouterr()
    assert said.out == "1\n"        # the number callers read is unchanged
    assert "Free memory (900 MB) is below" in said.err
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    assert cal.main(["--volume", "middle", "--no-probe"]) == 0
    assert capsys.readouterr().err == ""
