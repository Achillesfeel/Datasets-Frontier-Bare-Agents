"""H015: launcher notes name the kind, every setting over the limit and the real number of launches."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("calibrate", Path(__file__).with_name("calibrate.py"))
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)


def test_h015_launcher_notes_match_every_setting(monkeypatch, capsys):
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
