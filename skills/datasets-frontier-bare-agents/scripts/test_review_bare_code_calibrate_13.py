"""Offline tests for the review items C123, C124, C125 and C127 in calibrate.py. No model and no paid program starts."""
import queue
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calibrate as cal  # noqa: E402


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


def test_c124_reveals_bug_staggered_workers_spin_in_windows_that_do_not_overlap(monkeypatch):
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
    print("PROOF_REACHED_C124", flush=True)
    assert len({who for who, _, _ in together}) == 3, "one early worker took more than one task"
    assert max(start for _, start, _ in together) < min(end for _, _, end in together), "the busy windows did not overlap"


def test_c124_a_real_pool_still_gives_a_reading(monkeypatch):
    monkeypatch.setattr(cal, "PROBE_SECONDS", 0.05)
    got = cal.probe(2)      # two real Python workers: the start signal must reach them however they are started
    assert got["speed_up_with_all_cores"] > 0 and got["share_kept_per_core"] > 0


def test_c125_reveals_bug_memory_below_the_reserve_is_reported_as_spare_left():
    for kind in ("doers", "no_tools"):
        got, notes = cal.settings(16, 900, None, False, kind)
        assert got == {"low": 1, "middle": 1, "upper": 1}
        print("PROOF_REACHED_C125", flush=True)
        assert not any("left spare" in n for n in notes), notes
        assert any("900 MB" in n and "below" in n and "floor" in n for n in notes), notes
    # One processor already gives 1 everywhere: the shortage is still said.
    got, notes = cal.settings(1, 2_100, None, False)
    assert got["upper"] == 1 and any("below" in n and "floor" in n for n in notes), notes
    # Enough for one agent beside the reserve: the plain cap note stays, and nothing claims a shortage.
    got, notes = cal.settings(16, 2_300, None, False)
    assert got["upper"] == 1 and any("left spare" in n for n in notes) and not any("floor" in n for n in notes)
    assert cal.settings(16, 14_000, None, False)[1] == []


def test_c127_reveals_bug_example_sentence_ignores_a_retuned_example(monkeypatch):
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    assert cal.reading(False)["example"] == ("Scaled from one laptop with 16 logical processors: "
                                             "doers 5, 10 and 16 at once; one-shots 6, 16 and 20.")
    monkeypatch.setattr(cal, "EXAMPLE", {"logical_processors": 24, "doers": {"low": 7, "middle": 11, "upper": 13},
                                         "no_tools": {"low": 9, "middle": 17, "upper": 19}})
    print("PROOF_REACHED_C127", flush=True)
    assert cal.reading(False)["example"] == ("Scaled from one laptop with 24 logical processors: "
                                             "doers 7, 11 and 13 at once; one-shots 9, 17 and 19.")


def supply(root, name, **signals):
    for file, text in signals.items():
        path = root / "class/power_supply" / name / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="ascii")


def test_c123_reveals_bug_idle_port_hides_a_charging_battery(tmp_path, monkeypatch):
    laptop = tmp_path / "laptop"
    supply(laptop, "ADP1", type="Mains")                    # the real charger: no readable "online" file
    supply(laptop, "port0", type="USB", online="0")
    supply(laptop, "BAT0", type="Battery", status="Charging")
    got = cal.linux_power(laptop)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: got)
    notes = cal.reading(False)["notes"]
    print("PROOF_REACHED_C123", flush=True)
    assert got["on_mains"] is True
    assert not any("Running on battery" in n or "mains or battery" in n for n in notes), notes


def test_c123_offline_ports_still_mean_battery_when_no_battery_says_charging(tmp_path):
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


def test_c124_reveals_bug_a_broken_start_line_is_not_reported(monkeypatch):
    monkeypatch.setattr(cal, "mp", SimpleNamespace(Pool=LatePool, Barrier=late_barrier))
    monkeypatch.setattr(cal, "_spin", lambda seconds: 100)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    got = cal.probe(4)
    notes = cal.reading(True)["notes"]
    print("PROOF_REACHED_C124_LATE", flush=True)
    assert got["share_kept_per_core"] == 1.0 and got.get("started_together") is False
    assert any("did not all start together" in n for n in notes), notes


def test_c124_workers_that_start_together_add_no_key_and_no_note(monkeypatch):
    monkeypatch.setattr(cal, "mp", SimpleNamespace(Pool=LatePool, Barrier=lambda parties: SimpleNamespace(wait=lambda timeout=None: 0)))
    monkeypatch.setattr(cal, "_spin", lambda seconds: 100)
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    assert cal.probe(4) == {"speed_up_with_all_cores": 4.0, "share_kept_per_core": 1.0}
    assert not any("start together" in n for n in cal.reading(True)["notes"])


def test_c125_reveals_bug_volume_prints_the_floor_without_a_word(monkeypatch, capsys):
    monkeypatch.setattr(cal, "group_limits", lambda: (None, None))
    monkeypatch.setattr(cal, "power", lambda: {"on_mains": True, "battery_saver": False})
    monkeypatch.setattr(cal, "memory_mb", lambda: (8_000, 900))
    assert cal.main(["--volume", "middle", "--no-probe"]) == 0
    said = capsys.readouterr()
    print("PROOF_REACHED_C125_VOLUME", flush=True)
    assert said.out == "1\n"        # the number callers read is unchanged
    assert "Free memory (900 MB) is below" in said.err
    monkeypatch.setattr(cal, "memory_mb", lambda: (32_000, 14_000))
    assert cal.main(["--volume", "middle", "--no-probe"]) == 0
    assert capsys.readouterr().err == ""
