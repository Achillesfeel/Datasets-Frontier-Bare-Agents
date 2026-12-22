from decimal import Decimal
from types import SimpleNamespace

import workflow


def test_x073_summary_suggests_python3_when_python_is_absent(tmp_path, monkeypatch, capsys):
    # Simulate stock Ubuntu or macOS: PATH has python3 but no python.
    monkeypatch.setattr(workflow, "on_path", lambda exe: "/usr/bin/python3" if exe == "python3" else None)
    job = SimpleNamespace(output=tmp_path, recipe="check", unconfirmed=0, ladder=[])
    runner = workflow.Run(job, Decimal("1"))
    code = runner.finish(0, "Draft check written. It has not been run.", verdict="check_draft")
    capsys.readouterr()
    assert code == 0
    text = (tmp_path / "SUMMARY.md").read_text("utf-8")
    assert '["python3", "-I", "-B", "/absolute/path/CHECK.draft.py"]' in text, text
    assert '["python", "-I"' not in text, "the example names an interpreter that is not on PATH"
