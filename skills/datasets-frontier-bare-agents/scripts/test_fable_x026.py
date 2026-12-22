"""X026: an --out-dir typed in another case than the folder on disk must still hide that folder's old answers."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


class Typed(type(Path())):
    """A path that compares by its exact spelling, as PosixPath does on macOS."""

    def __eq__(self, other):
        return str(self) == str(other)

    def __hash__(self):
        return hash(str(self))


def test_x026_out_dir_typed_in_other_case(tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / "answers").mkdir(parents=True)
    (work / "p.md").write_text("packet", encoding="utf-8")
    (work / "answers" / "p.answer.md").write_text("old answer", encoding="utf-8")
    typed = work / "Answers"
    if not typed.exists():
        pytest.skip("needs a file system that ignores case, as macOS and Windows have by default")

    # macOS: resolve() keeps the spelling the user typed, and paths compare case-sensitively
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Typed(os.path.abspath(self)))

    got = ro.packet_list(None, str(work), "**/*.md", str(typed))

    assert [p.name for p in got] == ["p.md"]
