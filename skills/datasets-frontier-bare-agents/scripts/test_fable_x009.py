"""X009: the documented commands must start with an interpreter name that stock Linux and macOS have."""
import re

import pytest

import bridge_batch

# The Python commands on a stock Ubuntu or macOS: there is no plain `python`.
STOCK_POSIX = {"python3"}


def test_x009_documented_commands_exist_on_posix(monkeypatch, capsys):
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("PYTHON_COLORS", raising=False)
    with pytest.raises(SystemExit) as stop:
        bridge_batch.main(["--help"])
    assert stop.value.code == 0
    shown = capsys.readouterr().out

    for where, text in (("docstring", bridge_batch.__doc__), ("--help", shown)):
        commands = re.findall(r"^[ \t]*(\S+) bridge_batch\.py --bridge ", text, re.MULTILINE)
        assert len(commands) == 3, f"{where}: expected the usage line and two examples, got {commands}"
        missing = [c for c in commands if c not in STOCK_POSIX]
        assert not missing, f"{where}: command not found on stock Linux or macOS: {missing}"
        # Windows often has only `python`, so the text must say so too.
        assert "On Windows, type `python` in place of `python3`" in text, where
