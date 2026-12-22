import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_x031_missing_cli_message_explains_alias_and_short_path(tmp_path, monkeypatch, capsys):
    # What Linux and macOS give when claude is only a shell alias or function, or when cron or launchd
    # start the script with a minimal PATH: the lookup finds nothing.
    monkeypatch.setattr(ro.shutil, "which", lambda *args, **kwargs: None)
    packet = tmp_path / "pack.md"
    packet.write_text("packet body\n", encoding="utf-8")

    code = ro.launch(None, [packet], "steps", 1, 0.5)

    err = capsys.readouterr().err
    assert code == 5
    assert "the claude CLI is not on PATH" in err
    assert "alias" in err, "the message must say that a shell alias or function does not count"
    assert "cron" in err and "launchd" in err, "the message must say that scheduled runs get a shorter PATH"
    assert "to PATH" in err, "the message must say what to do"
    assert not (tmp_path / "answers").exists()
