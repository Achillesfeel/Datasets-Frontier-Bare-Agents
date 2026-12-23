import workflow

NOTE = (
    b"xcode-select: note: No developer tools were found, requesting install.\n"
    b"If developer tools are located at a non-default location on disk, use `sudo xcode-select --switch "
    b"path/to/Xcode.app` to specify the Xcode that you wish to use for command line developer tools, "
    b"and cancel the installation dialog.\nSee `man xcode-select` for more details.\n"
)
XCRUN = (
    b"xcrun: error: invalid active developer path (/Library/Developer/CommandLineTools), "
    b"missing xcrun at: /Library/Developer/CommandLineTools/usr/bin/xcrun\n"
)
TRACE = b"Traceback (most recent call last):\nAssertionError: total is wrong\n"


def test_x055_macos_python_stub_cannot_run(tmp_path, monkeypatch):
    """The platform and the stub's output are simulated. No Mac is needed."""
    monkeypatch.setattr(workflow.sys, "platform", "darwin")
    log = tmp_path / "check.log"
    stub = ["/usr/bin/python3", "check.py"]
    others = (
        ["/opt/homebrew/bin/python3", "check.py"],
        ["/usr/local/bin/python3", "-m", "pytest"],
        ["/bin/bash", "run.sh"],
    )
    for text in (NOTE, XCRUN):
        log.write_bytes(text)
        assert workflow.cannot_run(1, log, stub), text
        assert workflow.cannot_run(1, log, ["/usr/bin/python3", "-m", "pytest"]), text
        assert not workflow.cannot_run(0, log, stub), text
        # Another program started, so a tool that it called was missing.
        for check in others:
            assert not workflow.cannot_run(1, log, check), (check, text)
        # The message beside other output came from a check that ran.
        for mixed in (text + TRACE, TRACE + text, b'expected "' + text):
            log.write_bytes(mixed)
            for check in (stub, *others):
                assert not workflow.cannot_run(1, log, check), (check, mixed)
    log.write_bytes(TRACE)
    assert not workflow.cannot_run(1, log, stub)
    # The same path on another system is a real Python.
    monkeypatch.setattr(workflow.sys, "platform", "linux")
    log.write_bytes(XCRUN)
    assert not workflow.cannot_run(1, log, stub)
