"""H014: a probe whose process pool cannot be built must count as not measured, not crash."""
importlib = __import__("importlib.util")
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("calibrate", Path(__file__).with_name("calibrate.py"))
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)


@pytest.mark.parametrize("error", [OSError(38, "Function not implemented"), ImportError("no working sem_open")])
def test_h014_probe_without_a_pool_still_prints_settings(monkeypatch, capsys, error):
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
