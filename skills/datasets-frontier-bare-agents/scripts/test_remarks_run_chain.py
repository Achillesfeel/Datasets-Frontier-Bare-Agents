import stat
from pathlib import Path

import pytest

import run_chain


def test_failed_swap_on_read_only_file_keeps_first_error_and_leaves_no_temp(tmp_path, monkeypatch):
    target = tmp_path / "a.md"
    target.write_bytes(b"old\n")
    target.chmod(stat.S_IREAD)

    def refuse(self, other):
        raise PermissionError("replace refused")

    monkeypatch.setattr(Path, "replace", refuse)
    try:
        with pytest.raises(PermissionError, match="replace refused"):
            run_chain.swap(target, b"new\n")
        assert [p.name for p in tmp_path.iterdir()] == ["a.md"]
        assert target.read_bytes() == b"old\n"
    finally:
        for p in tmp_path.iterdir():
            p.chmod(stat.S_IREAD | stat.S_IWRITE)
