from pathlib import Path

import pytest

import flow_io


def test_g133_unresolved_root_is_not_a_change(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.txt").write_bytes(b"x\n")
    monkeypatch.chdir(tmp_path)
    rel = Path("proj")  # not fully resolved, like a root under a link or mapped drive
    # Nothing changed, so this must not raise.
    flow_io.verify(rel, {"sub/a.txt": b"x\n"})
    # Real changes and indirect names below the root are still refused.
    with pytest.raises(ValueError, match="file changed"):
        flow_io.verify(rel, {"sub/a.txt": b"y\n"})
    with pytest.raises(ValueError, match="reached through a symlink"):
        flow_io.verify(rel, {"sub/../sub/a.txt": b"x\n"})
    with pytest.raises(ValueError, match="file changed"):
        flow_io.verify(rel, {"sub/missing.txt": b"x\n"})
