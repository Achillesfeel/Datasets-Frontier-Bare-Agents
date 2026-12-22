import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_h025_out_dir_that_is_a_file_gives_message_and_exit_code(tmp_path, monkeypatch, capsys):
    steps = tmp_path / "steps.md"
    steps.write_text("Summarise the packet.\n", encoding="utf-8")
    packet = tmp_path / "pack.md"
    packet.write_text("some text to read\n", encoding="utf-8")
    blocker = tmp_path / "results.txt"
    blocker.write_text("an existing file, not a folder\n", encoding="utf-8")

    def no_agent(*args, **kwargs):
        raise AssertionError("no agent may be started when the out dir cannot be used")

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude-not-real")
    monkeypatch.setattr(ro, "load_check", no_agent)
    monkeypatch.setattr(ro, "run_one", no_agent)

    code = ro.main(["--prompt-file", str(steps), "--packet", str(packet), "--model", "haiku",
                    "--budget-usd", "0.5", "--out-dir", str(blocker)])

    err = capsys.readouterr().err
    assert code == 2
    assert "run_oneshot: cannot use" in err
    assert str(blocker) in err
    assert "Traceback" not in err
    assert blocker.read_text(encoding="utf-8") == "an existing file, not a folder\n"
