import json
import sys

import pytest

import workflow


def test_x061_normalised_names_are_not_distinct(tmp_path):
    # APFS treats these two spellings as one file. The rule is on the strings, so it shows on any file system.
    composed, decomposed = "caf\u00e9.py", "cafe\u0301.py"
    assert composed != decomposed
    root = tmp_path / "root"
    root.mkdir()
    for name in (composed, decomposed):
        (root / name).write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "prefetch.py").write_text("", encoding="utf-8")
    job = tmp_path / "job.json"
    job.write_text(
        json.dumps(
            {
                "root": "root",
                "files": [composed, decomposed],
                "output": "out",
                "request": "change x",
                "prefetch": "prefetch.py",
                "check": [sys.executable, "-c", "pass"],
                "recipe": "quick",
                "model": "sonnet",
                "budget_usd": 0.5,
                "jobs": 1,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expected distinct file names"):
        workflow.Job(job, None)
