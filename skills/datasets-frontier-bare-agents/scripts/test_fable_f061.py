import hashlib
import threading

import pytest

import run_tool_worker as tw


def test_f061_trees_are_hashed_side_by_side_in_blocks(tmp_path, monkeypatch):
    size, block = 3 << 20, 1 << 20
    folders = [tmp_path / f"w{i}" for i in range(4)]
    for i, folder in enumerate(folders):   # w0 and w1 are equal, and so are w2 and w3
        skill = folder / ".claude" / "skills" / "kept"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("skill", encoding="utf-8")
        (skill / "asset.bin").write_bytes(bytes([i // 2]) * size)

    real = hashlib.sha256
    together = threading.Barrier(4)
    interrupting, started, released = threading.Event(), threading.Event(), threading.Event()
    sizes, overlaps, listed = [], [], []

    class Spy:
        def __init__(self, data=b""):
            self.real = real()
            if data:
                self.update(data)

        def update(self, data):
            sizes.append(len(data))
            if interrupting.is_set():
                started.set()
                released.wait(10)
            elif len(data) >= block:
                try:
                    together.wait(timeout=5)   # passes only with all four folders being hashed at once
                    overlaps.append(1)
                except threading.BrokenBarrierError:
                    pass
            self.real.update(data)

        def hexdigest(self):
            return self.real.hexdigest()

    monkeypatch.setattr(tw.hashlib, "sha256", Spy)
    monkeypatch.setattr(tw, "listed_skills", lambda cmd, folder: listed.append(folder.name) or ["kept", folder.name])
    assert tw.discover_hidden([], folders, ["kept"], 4) == [["w0"], ["w0"], ["w2"], ["w2"]]
    assert sorted(listed) == ["w0", "w2"]
    assert overlaps, "the folders were hashed one after another"
    assert max(sizes) <= block, "a file was hashed whole"

    def interrupted_wait(*args, **kwargs):
        assert started.wait(10)
        raise KeyboardInterrupt

    sizes.clear()
    interrupting.set()
    monkeypatch.setattr(tw.concurrent.futures, "wait", interrupted_wait)
    monkeypatch.setattr(tw, "kill_all_trees", released.set)   # called once the threads were told to stop
    before = set(threading.enumerate())
    with pytest.raises(KeyboardInterrupt):
        tw.discover_hidden([], folders, ["kept"], 4)
    # A hashing thread the interrupt left running is waited for, so the blocks it goes on to hash are counted.
    for thread in set(threading.enumerate()) - before:
        thread.join(30)
    assert sum(sizes) <= 4 * (block + 5), "hashing went on after the interrupt"
