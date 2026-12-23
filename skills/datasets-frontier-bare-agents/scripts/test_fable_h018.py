from pathlib import Path

import pytest

import flow_io


def test_h018_relative_root_passes(tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / "pkg").mkdir(parents=True)
    (work / "pkg" / "a.txt").write_bytes(b"same bytes\n")
    (tmp_path / "outside.txt").write_bytes(b"same bytes\n")
    monkeypatch.chdir(work)
    # An unchanged file under a relative root must not be reported as changed.
    flow_io.verify(Path("."), {"pkg/a.txt": b"same bytes\n"})
    # A real change is still refused.
    with pytest.raises(ValueError, match="file changed: pkg/a.txt"):
        flow_io.verify(Path("."), {"pkg/a.txt": b"other bytes\n"})
    # A name that escapes the root is still refused.
    with pytest.raises(ValueError, match="reached through a symlink"):
        flow_io.verify(Path("."), {"../outside.txt": b"same bytes\n"})
