"""Offline test for calibrate.py: settings follow what this process may use, and a useless probe is skipped."""
import calibrate as cal

MB = 2**20


def test_f016_settings_follow_the_process_allowance(tmp_path, monkeypatch, capsys):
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
