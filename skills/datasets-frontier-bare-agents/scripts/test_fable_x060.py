import json
import sys
from pathlib import Path, PurePath

import pytest

import workflow


def test_x060_output_inside_root_by_other_case(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    (base / "Project").mkdir()
    (base / "Project" / "a.py").write_text("x = 1\n")
    if not (base / "project").exists():
        pytest.skip("needs a case-insensitive file system")
    (base / "prefetch.py").write_text("")
    (base / "launcher.py").write_text("")
    job = base / "job.json"
    job.write_text(
        json.dumps(
            {
                "root": "Project",
                "files": ["a.py"],
                "output": "project/out",
                "request": "change x",
                "prefetch": "prefetch.py",
                "check": [sys.executable, "-c", "pass"],
                "recipe": "quick",
                "model": "sonnet",
                "budget_usd": 0.5,
                "jobs": 1,
            }
        )
    )

    def case_sensitive(self, other):
        """What POSIX paths do: compare the parts as plain strings."""
        parts = Path(other).parts
        return self.parts[: len(parts)] == parts

    monkeypatch.setattr(PurePath, "is_relative_to", case_sensitive)
    with pytest.raises(ValueError, match="outside root"):
        workflow.Job(job, base / "launcher.py")
    assert not (base / "Project" / "out").exists()
