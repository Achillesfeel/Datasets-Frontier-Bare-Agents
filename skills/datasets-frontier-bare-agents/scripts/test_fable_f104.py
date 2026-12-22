import json
import os
import shutil

import workflow


def test_f104_oserror_reason_names_the_error(tmp_path, monkeypatch, capsys):
    secret = str(tmp_path / "private" / "a.txt")
    cases = [
        (shutil.Error([(secret, secret + ".bak", "copy failed")]), "Error (I/O)"),
        (shutil.SameFileError(f"{secret!r} and {secret!r} are the same file"), "SameFileError (I/O)"),
        (OSError(9, "Bad file descriptor", 7), "Bad file descriptor (I/O)"),
        (OSError(13, "Permission denied", os.fsencode(secret)), "Permission denied (a.txt)"),
        (FileNotFoundError(2, "No such file or directory", secret), "No such file or directory (a.txt)"),
    ]
    state = {}

    class FakeJob:
        recipe, unconfirmed, ladder, timeout = "quick", 0, [], 60

        def __init__(self, *args):
            self.output = tmp_path / f"out{state['i']}"

        def plan(self):
            return {"ceiling_usd": 0.1}

    def execute(self):
        raise cases[state["i"]][0]

    monkeypatch.setattr(workflow, "Job", FakeJob)
    monkeypatch.setattr(workflow.Run, "execute", execute)
    for i, (_, expected) in enumerate(cases):
        state["i"] = i
        code = workflow.main(["run", "job.json", "--execute", "--cap-usd", "1"])
        out, err = capsys.readouterr()
        reason = json.loads(out.strip().splitlines()[-1])["reason"]
        assert reason == expected, reason
        assert code == 4
        assert "private" not in reason
        folder = tmp_path / f"out{i}"
        assert (folder / "result.json").is_file() and (folder / "SUMMARY.md").is_file()
        if i < 2:
            assert "workflow:" in err
        if i == 0:
            assert "copy failed" in err
