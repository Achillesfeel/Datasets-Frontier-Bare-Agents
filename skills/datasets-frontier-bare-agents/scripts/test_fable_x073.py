from decimal import Decimal
from types import SimpleNamespace

import pytest

import workflow


@pytest.mark.parametrize("found, named, other", [
    (("python3",), "python3", "python"),            # stock Ubuntu or macOS: python3 but no python
    (("python",), "python", "python3"),             # stock Windows: python but no python3
    (("python", "python3"), "python", "python3"),   # both: python, as the summary always said
])
def test_x073_summary_names_an_interpreter_that_is_on_path(tmp_path, monkeypatch, capsys, found, named, other):
    monkeypatch.setattr(workflow, "on_path", lambda exe: f"/usr/bin/{exe}" if exe in found else None)
    job = SimpleNamespace(output=tmp_path, recipe="check", unconfirmed=0, ladder=[])
    runner = workflow.Run(job, Decimal("1"))
    code = runner.finish(0, "Draft check written. It has not been run.", verdict="check_draft")
    capsys.readouterr()
    assert code == 0
    text = (tmp_path / "SUMMARY.md").read_text("utf-8")
    assert f'["{named}", "-I", "-B", "/absolute/path/CHECK.draft.py"]' in text, text
    assert f'["{other}", "-I"' not in text, "the example names the wrong interpreter"
