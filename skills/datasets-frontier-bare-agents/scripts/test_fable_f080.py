from types import SimpleNamespace

import workflow


def test_f080_only_a_check_that_never_started_stops_the_run(tmp_path, monkeypatch):
    log = tmp_path / "builds" / "baseline" / "check.log"
    log.parent.mkdir(parents=True)
    direct = ["python", "-I", "-B", "checks/check.py"]
    shell = ["powershell", "-Command", "python check.py"]
    tox = ["python", "-m", "tox"]

    def stopped(code, text, check):
        log.write_bytes(text.encode())
        monkeypatch.setattr(workflow, "build", lambda *args: {"check_exit": code})
        job = SimpleNamespace(check=check, ladder=[])
        run = SimpleNamespace(job=job, stages=[], originals={}, out=tmp_path)
        run.timed = lambda event, name, files: workflow.Run.timed(run, event, name, files)
        try:
            workflow.Run.check_untouched(run, "baseline")
        except workflow.Stop:
            return True
        return False

    missing = "can't open file 'check.py': [Errno 2] No such file or directory\n"
    child = "python: can't open file 'missing.py': [Errno 2] No such file or directory\n"
    cmd = "'nope' is not recognized as an internal or external command,\r\noperable program or batch file.\r\n"

    # The check ran and failed. It only mentioned or quoted such a message.
    for check in (direct, shell, tox):
        assert not stopped(1, "AssertionError: expected 'missing input', got \"can't open file 'x.txt'\"\n", check)
        assert not stopped(1, "can't open file 'data.txt'\n", check)
        assert not stopped(2, "mytool: can't open file 'data.txt'\n", check)
        assert not stopped(1, "AssertionError: expected 'x', got \"" + cmd.strip() + "\"\n", check)
        assert not stopped(1, "AssertionError: got \"" + child.strip() + "\"\n", check)
        assert not stopped(0, cmd, check)

    # The check ran and a child process of its own could not start.
    assert not stopped(1, cmd, direct)
    assert not stopped(2, child, direct)

    # The check never started, whatever exit code a wrapper passes on.
    assert stopped(2, "/usr/bin/python3: " + missing, direct)
    assert stopped(2, "C:\\Users\\O'Brien\\Python312\\python.exe: " + missing, direct)
    assert stopped(1, "C:\\Program Files\\Python312\\python.exe: " + missing, shell)
    assert stopped(1, "python : C:\\Python312\\python.exe: " + missing, shell)
    # `python -m tox` opens no script file of its own, so the message came from a check that ran (H048).
    assert not stopped(1, "python3.12: " + missing + "tox: exit 2\n", tox)
    assert stopped(1, cmd, ["cmd", "/c", "nope"])
    assert stopped(1, cmd.replace("nope", '"C:\\my tools\\nope"'), ["cmd", "/c", "nope"])

    # Documented: the shell's own exit codes count without a message.
    assert all(stopped(code, "", direct) for code in (126, 127, 9009))
