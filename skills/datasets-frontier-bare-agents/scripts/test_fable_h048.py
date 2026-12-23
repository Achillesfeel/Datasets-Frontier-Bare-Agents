import workflow

NOT_FOUND = b"AssertionError: Must hold 1\n'sometool' is not recognized as an internal or external command,\n"
CHILD = b"python.exe: can't open file '/job/helper.py': [Errno 2] No such file or directory\n"
OWN = b"python.exe: can't open file '/job/check.py': [Errno 2] No such file or directory\n"


def test_h048_python_option_values_are_not_the_script(tmp_path):
    log = tmp_path / "check.log"
    launches = (
        ["python.exe", "-X", "utf8", "check.py"],
        ["python.exe", "-W", "error", "check.py"],
        ["python.exe", "-I", "-B", "-X", "utf8", "check.py"],
        ["python.exe", "-m", "pytest", "tests/test_x.py"],
    )
    for tail in (NOT_FOUND, CHILD):
        log.write_bytes(tail)
        for check in launches:
            # The check ran and failed with exit 1, so it is a normal failing baseline.
            assert not workflow.cannot_run(1, log, check), (tail, check)
    # Exit 2 is also what Python gives for a script it cannot open, so the exit code must not decide this one.
    log.write_bytes(CHILD)
    assert not workflow.cannot_run(2, log, ["python.exe", "-X", "utf8", "check.py"])
    # The interpreter's own failure to open its script still counts, whatever options come first.
    log.write_bytes(OWN)
    assert workflow.cannot_run(2, log, ["python.exe", "-X", "utf8", "check.py"])
    assert workflow.cannot_run(2, log, ["python.exe", "-I", "-B", "check.py"])
