"""Offline test for X015: calibrate.py reads mains and Low Power Mode on macOS. pmset is faked."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

BATTERY, AC = "Now drawing from 'Battery Power'\n", "Now drawing from 'AC Power'\n"
LOW, OLD = "Currently in use:\n standby 1\n lowpowermode         1\n", "Currently in use:\n standby 1\n"


def on_mac(monkeypatch, batt, modes, act, **paths):
    """Run act(calibrate) as a Mac would. Results are checked after os.name is restored, as pytest needs it."""
    spec = importlib.util.spec_from_file_location("calibrate", Path(__file__).with_name("calibrate.py"))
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


def test_x015_macos_power_signals_lower_the_settings(monkeypatch, tmp_path, capsys):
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
