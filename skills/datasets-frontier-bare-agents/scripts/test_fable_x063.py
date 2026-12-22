import json
import os
import sys
from pathlib import Path

import pytest

import workflow


def test_x063_listed_name_must_match_disk_spelling(tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    (root / "utils.py").write_text("X = 1\n")
    (root / "app.py").write_text("import utils\n")
    (tmp_path / "pack.py").write_text("")
    if not (root / "Utils.py").is_file():
        # Case-sensitive volume: answer is_file the way a case-insensitive one (macOS default) does.
        real = Path.is_file

        def is_file(self, *args, **kwargs):
            try:
                names = os.listdir(self.parent)
            except OSError:
                return False
            match = [n for n in names if n.lower() == self.name.lower()]
            return bool(match) and real(self.parent / match[0], *args, **kwargs)

        monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(workflow.bare, "check_model", lambda model: None)

    def job(label, files):
        cfg = dict(
            root="src",
            files=files,
            output="out-" + label,
            request="tidy",
            prefetch="pack.py",
            check=[sys.executable, "-c", "pass"],
            recipe="quick",
            model="m",
            budget_usd=0.1,
            jobs=1,
        )
        path = tmp_path / (label + ".json")
        path.write_text(json.dumps(cfg))
        return workflow.Job(path, None)

    # The file on disk is utils.py, so the listed spelling Utils.py must be refused.
    with pytest.raises(ValueError, match="invalid or missing relative file 'Utils.py'"):
        job("wrong", ["Utils.py", "app.py"])
    assert job("right", ["utils.py", "app.py"]).files == ["utils.py", "app.py"]
