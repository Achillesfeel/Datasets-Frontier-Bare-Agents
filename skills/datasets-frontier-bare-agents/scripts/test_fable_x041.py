import argparse
import contextlib
import importlib.util
import os
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_tool_worker", Path(__file__).with_name("run_tool_worker.py"))
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def test_x041_warns_when_no_folder_has_the_key_file(tmp_path, monkeypatch, capsys):
    folders = [tmp_path / "a", tmp_path / "b"]
    for folder in folders:
        folder.mkdir()
        (folder / "key.txt").write_text("acct\n", encoding="utf-8")

    real_open = Path.open

    def exact_open(self, *args, **kwargs):
        # Linux and macOS: a file opens only under its exact name, capitals included.
        if self.name not in os.listdir(self.parent):
            raise FileNotFoundError(str(self))
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", exact_open)
    monkeypatch.setattr(tw, "probe", lambda cmd, folder, timeout: {"input_tokens": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw, "run_one", lambda cmd, folder, template, timeout: {
        "folder": str(folder), "ok": True, "error": None, "turns": 1, "cost_usd": 0.0})
    monkeypatch.setattr(tw.bare, "exit_on_signals", contextlib.nullcontext)

    def wave(key_file):
        a = argparse.Namespace(skill=[], skills="off", jobs=2, timeout=5, pulse_seconds=0, control=None,
                               key_file=key_file, per_key=1, max_overhead_tokens=12000)
        code = tw.run_wave(a, ["claude"], folders, [], "task", None)
        return code, capsys.readouterr().err

    code, err = wave("Key.txt")
    assert code == 0
    assert "Key.txt" in err and "own key" in err, "no warning that --key-file matched no folder"

    code, err = wave("key.txt")
    assert code == 0
    assert "own key" not in err
