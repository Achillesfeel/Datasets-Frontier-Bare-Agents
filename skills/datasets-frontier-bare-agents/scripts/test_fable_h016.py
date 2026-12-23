"""Offline test for H016: the help text says on which systems a CPU allowance is read. No agent starts."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("calibrate", Path(__file__).with_name("calibrate.py"))
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)


def test_h016_help_limits_the_allowance_claim_to_linux(capsys):
    with pytest.raises(SystemExit) as stopped:
        cal.main(["--help"])
    assert stopped.value.code == 0
    sentences = " ".join(capsys.readouterr().out.split()).split(". ")

    claims = [s for s in sentences if "CPU affinity" in s]
    assert len(claims) == 1
    assert claims[0].startswith("On Linux,"), "the allowance is read on Linux only, but the help does not say so"
    assert any("Windows and macOS" in s and "not read" in s for s in sentences)
