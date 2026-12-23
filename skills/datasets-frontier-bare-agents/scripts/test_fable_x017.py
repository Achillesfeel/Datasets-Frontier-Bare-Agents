"""X017: a symlink is refused as a symlink, not as a changed file; a linked root is accepted.

Real symlinks are used where the system allows them. Elsewhere (Windows without the privilege) a copy stands
in for the link and Path.resolve is patched to follow it. The swapped build folder is always simulated.
"""
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import flow_io


def test_x017_symlink_is_not_reported_as_a_changed_file(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    root = base / "proj"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "README.md").write_bytes(b"data")
    links = []  # (link, target, path that must exist for the link to be active)
    original = Path.resolve

    def resolve(self, strict=False):
        found = original(self, strict)
        for link, target, marker in links:
            if (found == link or link in found.parents) and marker.exists():
                return target / found.relative_to(link)
        return found

    def make_link(link, target):
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except OSError:
            (shutil.copytree if target.is_dir() else shutil.copyfile)(target, link)
            links.append((link, target, base))

    monkeypatch.setattr(Path, "resolve", resolve)
    make_link(root / "README.md", root / "docs" / "README.md")
    make_link(root / "linked", root / "docs")
    make_link(base / "alias", root)

    for name in ("README.md", "linked/README.md"):
        with pytest.raises(ValueError, match=f"symlink: {name}"):
            flow_io.verify(root, {name: b"data"})
    flow_io.verify(base / "alias", {"docs/README.md": b"data"})
    with pytest.raises(ValueError, match="file changed: docs/README.md"):
        flow_io.verify(base / "alias", {"docs/README.md": b"other"})

    # The check leaves a marker; from then on src resolves to another tree with identical bytes.
    src = base / "out" / "builds" / "one" / "src"
    links.append((src, root / "docs", src / "swapped"))
    check = [sys.executable, "-c", "open('swapped', 'w').close()"]
    job = SimpleNamespace(output=base / "out", root=root, check=check, timeout=60, share_check_output=False)
    with pytest.raises(ValueError, match="check replaced the build folder"):
        flow_io.build(job, "one", {"README.md": b"data"})
    assert (src / "swapped").exists()
