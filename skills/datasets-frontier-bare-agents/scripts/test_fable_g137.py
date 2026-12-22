from pathlib import Path

import pytest

import flow_io


def test_g137_unresolved_root_is_not_file_changed(tmp_path, monkeypatch):
    real = tmp_path / "real"
    real.mkdir()
    (real / "label.txt").write_bytes(b"same\n")
    root = tmp_path / "link"
    try:
        root.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError):
        # No right to create links here (Windows): a relative root is unresolved in the same way.
        monkeypatch.chdir(tmp_path)
        root = Path("real")
    # Nothing changed, so an unresolved root must not be reported as a changed file.
    flow_io.verify(root, {"label.txt": b"same\n"})
    # A real byte mismatch is still refused with the same message.
    with pytest.raises(ValueError, match="file changed: label.txt"):
        flow_io.verify(root, {"label.txt": b"other\n"})
