"""X014: on macOS free memory must be read from vm_stat so the memory cap applies. macOS is simulated."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

spec = importlib.util.spec_from_file_location("calibrate", Path(__file__).with_name("calibrate.py"))
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               20000.
Pages active:                            150000.
Pages inactive:                           60000.
Pages speculative:                        16000.
Pages wired down:                         90000.
"""


def test_x014_macos_free_memory_is_read_and_caps_settings(monkeypatch):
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
