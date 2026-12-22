"""X018: build() must carry the executable bits of the source files into the build copy.

Windows has no executable bit to observe, so the test records Path.chmod. The source is named
check.cmd because Windows stat reports executable bits for .cmd files; on POSIX it is chmod 0755.
"""
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import flow_io


def test_x018_build_keeps_executable_bits(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    origin = root / "check.cmd"
    origin.write_bytes(b"exit 0\n")
    origin.chmod(0o755)
    assert origin.stat().st_mode & 0o111, "the source must look executable for this test"

    calls = []
    real = Path.chmod

    def fake(self, mode, **kw):
        calls.append((Path(self), mode))
        return real(self, mode, **kw)

    monkeypatch.setattr(Path, "chmod", fake)
    job = SimpleNamespace(
        root=root,
        output=tmp_path / "out",
        check=[sys.executable, "-c", "pass"],
        witness=None,
        timeout=60,
        share_check_output=False,
    )
    feedback = flow_io.build(job, "c1", {"check.cmd": b"exit 0\n"})
    assert feedback == {"check_exit": 0}

    built = tmp_path / "out" / "builds" / "c1" / "src" / "check.cmd"
    assert any(p == built and mode & 0o111 for p, mode in calls), "executable bits were not copied to the build tree"
    if os.name != "nt":
        assert built.stat().st_mode & 0o100
