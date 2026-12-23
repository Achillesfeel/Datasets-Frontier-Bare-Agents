"""Offline tests for calibrate.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_calibrate.py
"""
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import calibrate as cal  # noqa: E402


def test_f014_idle_usb_ports_without_a_battery_are_not_battery_power(tmp_path, monkeypatch):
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
def test_f015_probe_stays_under_the_windows_handle_limit(monkeypatch):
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


def test_f017_each_unmeasured_reading_is_named(monkeypatch):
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
