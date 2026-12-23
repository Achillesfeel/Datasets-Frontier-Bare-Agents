"""Review slice bare-tests-fable_run_chain-55: checks that do not depend on the machine they run on. No claude call.

Run with: python -m pytest -q test_review_bare_tests_fable_run_chain_55.py
"""
import subprocess
import sys
import threading

import bare
import run_oneshot as ro
import run_tool_worker as tw
import test_fable_x005 as x005
import test_fable_x015 as x015
import test_launcher_fixes as lf


def test_c257_every_worker_is_read_as_utf8_whatever_the_locale(tmp_path, monkeypatch):
    """Where the locale is already UTF-8, decoded text cannot show a dropped encoding: look at what Popen is given."""
    real, seen = subprocess.Popen, []

    def spy(args, *rest, **kwargs):
        if list(args[:2]) == [sys.executable, "-c"]:   # the stand-in workers only, not taskkill
            seen.append(kwargs.get("encoding"))
        return real(args, *rest, **kwargs)

    monkeypatch.setattr(bare.subprocess, "Popen", spy)
    packet = tmp_path / "p.md"
    packet.write_text("note", encoding="utf-8")
    oneshot = [sys.executable, "-c", lf.ONESHOT_CHILD]

    assert tw.run_one(lf.STDIN_CMD, tmp_path, "do it", 60)["report"]
    assert tw.probe(lf.STDIN_CMD, tmp_path, 60)["input_tokens"] == 7
    assert tw.listed_skills(lf.FAKE_CMD, tmp_path, 60)
    assert ro.run_one(oneshot, bare.worker_env(), "task", packet, tmp_path / "a.md", 60)["ok"]
    assert ro.probe(oneshot, bare.worker_env(), 60)["input_tokens"] == 7

    assert seen == ["utf-8"] * 5


def test_c245_a_leftover_still_running_is_reported_however_late_it_is_looked_at(tmp_path):
    """x005 waits with gone(): an unstopped leftover must read as not stopped, and one stopped late as stopped."""
    leftover = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdin=subprocess.DEVNULL)
    try:
        assert x005.gone(lambda: leftover.poll() is None, limit=0.3) is False
        threading.Timer(0.3, leftover.kill).start()
        assert x005.gone(lambda: leftover.poll() is None, limit=30) is True   # returns when it ends, not at the limit
    finally:
        leftover.kill()
        leftover.wait()


def test_c246_a_mac_with_its_own_paths_never_reads_sysfs(monkeypatch):
    """x015 fakes only pmset for its Mac cases: that holds only while no sysfs reader is reached on darwin."""
    def host_sysfs(*args, **kwargs):
        raise AssertionError("the host's /sys was read for a Mac")

    got, calls = x015.on_mac(monkeypatch, x015.BATTERY, x015.LOW, lambda cal: cal.power(), linux_power=host_sysfs)
    assert got == {"on_mains": False, "battery_saver": True}
    assert calls == 2
    notes = x015.on_mac(monkeypatch, x015.BATTERY, x015.LOW, lambda cal: cal.reading(False), linux_power=host_sysfs)[0]["notes"]
    assert any("Running on battery" in n for n in notes)
