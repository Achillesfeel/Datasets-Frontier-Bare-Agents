import pytest

import synthesis_check


def test_g145_error_message_not_escaped_twice(tmp_path, monkeypatch, capsys):
    exc = OSError(2, "No such file or directory", r"C:\data\FINDERS.json")

    def fake_load(path):
        raise exc

    monkeypatch.setattr(synthesis_check, "load", fake_load)
    with pytest.raises(SystemExit) as stopped:
        synthesis_check.main([str(tmp_path / "FINDERS.json"), str(tmp_path / "SYNTHESIS.json")])
    assert stopped.value.code == 2
    err = capsys.readouterr().err
    # The message is shown as Python wrote it: no extra quotes around it,
    # and no second round of backslash escaping.
    assert f"error: {exc}" in err
    assert "\\" * 4 not in err
    assert not err.rstrip().endswith('"')
