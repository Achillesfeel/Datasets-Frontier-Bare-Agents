import types
from decimal import Decimal

import pytest

import workflow


def test_h058_invalid_edits_keep_other_writers(monkeypatch, tmp_path):
    job = types.SimpleNamespace(context="",
        output=tmp_path / "out", editable=["a.py"], recipe="contest", timeout=60, challenge=False, ladder=[]
    )
    run = workflow.Run(job, Decimal("1"))
    run.originals = {"a.py": b"x = 1\n"}
    built, reviewed = [], []

    def fake_apply(originals, editable, reply):
        if any(edit["line"] > 1 for edit in reply["edits"]):
            raise ValueError("line 99 is past the end of a.py")
        return {"a.py": b"x = 2\n"}

    def fake_build(job, name, files, witness=None):
        built.append(name)
        return {"check_exit": 0}

    def fake_ask(wave, payloads, tolerate=False):
        reviewed.append((wave, sorted(payloads)))
        return {name: {"status": "unchanged", "edits": [], "reason": "ok"} for name in payloads}

    monkeypatch.setattr(workflow, "apply_lines", fake_apply)
    monkeypatch.setattr(workflow, "build", fake_build)
    monkeypatch.setattr(workflow, "patch", lambda originals, files: "-x = 1\n+x = 2\n")
    monkeypatch.setattr(run, "ask", fake_ask)
    bad = {"status": "fix", "edits": [{"file": "a.py", "line": 99, "text": "x = 2"}], "reason": "r"}
    good = {"status": "fix", "edits": [{"file": "a.py", "line": 1, "text": "x = 2"}], "reason": "r"}

    # w1 cannot be applied. w2 was paid for too, so it must still be built and reviewed.
    run.evaluate({"w1": bad, "w2": good})

    assert built == ["w2"]
    assert reviewed == [("review", ["w2"])]
    assert run.candidates["w1"]["failure"].startswith("invalid edits: ")
    assert not run.candidates["w1"]["eligible"]
    assert run.finalists() == ["w2"]

    # With nothing built, the invalid edits still stop the run as before.
    with pytest.raises(ValueError):
        run.evaluate({"w1": bad})
