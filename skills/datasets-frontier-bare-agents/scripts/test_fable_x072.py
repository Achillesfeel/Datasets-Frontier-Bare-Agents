import json
import os
import sys
from pathlib import Path

import pytest

import workflow


def test_x072_listed_name_case_must_match_disk(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    (base / "src").mkdir()
    (base / "src" / "Helpers.py").write_text("X = 1\n")
    (base / "prefetch.py").write_text("")
    monkeypatch.setattr(workflow.bare, "check_model", lambda model: None)

    # Simulate a case-insensitive volume (the macOS default) wherever the test runs.
    real = Path.is_file

    def is_file(self, *args, **kwargs):
        if real(self, *args, **kwargs):
            return True
        try:
            entries = os.listdir(self.parent)
        except OSError:
            return False
        return any(e.casefold() == self.name.casefold() and real(self.parent / e) for e in entries)

    monkeypatch.setattr(Path, "is_file", is_file)

    def job(name, output):
        cfg = dict(
            root="src",
            files=[name],
            output=output,
            request="Make X two.",
            prefetch="prefetch.py",
            check=[sys.executable, "-c", "pass"],
            recipe="quick",
            model="any-model",
            effort=next(iter(workflow.bare.EFFORTS)),
            budget_usd=0.1,
            jobs=1,
        )
        path = base / (output + ".json")
        path.write_text(json.dumps(cfg))
        return workflow.Job(path, None)

    # The spelling that matches the disk is still accepted.
    assert job("Helpers.py", "out1").files == ["Helpers.py"]
    # A spelling that differs only in case is rejected at plan time, as on Linux.
    with pytest.raises(ValueError, match="invalid or missing relative file"):
        job("helpers.py", "out2")
