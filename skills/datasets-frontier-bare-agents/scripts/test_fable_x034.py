"""X034: an answer must never land on a packet of its own run, however the packet's name is spelled."""
import contextlib
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


@pytest.mark.parametrize("case", ["other_spelling", "directory"])
def test_x034_answer_path_is_not_a_packet(tmp_path, monkeypatch, case):
    a, b, steps = tmp_path / "a", tmp_path / "b", tmp_path / "steps.md"
    a.mkdir()
    b.mkdir()
    steps.write_text("Do it.", encoding="utf-8")
    second, first = a / "pack.md", b / "Pack.answer.md"
    second.write_text("second packet", encoding="utf-8")
    if case == "directory":
        (b / "pack.answer.md").mkdir()
        packets = [second]
    else:
        first.write_text("first packet", encoding="utf-8")
        if not (b / "pack.answer.md").exists():   # case-sensitive disk: a link makes both spellings one file
            os.link(first, b / "pack.answer.md")
        packets = [first, second]
    # As on macOS: resolve() makes the path absolute but keeps the spelling that was typed.
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Path(os.path.abspath(self)))
    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro.bare, "worker_env", lambda names: {})
    monkeypatch.setattr(ro.bare, "exit_on_signals", contextlib.nullcontext)
    monkeypatch.setattr(ro, "load_check", lambda cmd, env, args, out_dir, say: setattr(args, "probe_cost", 0.0) or 0)
    reply = json.dumps({"type": "result", "is_error": False, "result": "the answer", "num_turns": 1, "total_cost_usd": 0.1,
                        "usage": {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                                  "output_tokens": 1}})
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: SimpleNamespace(stdout=reply, stderr="", returncode=0))

    argv = ["--prompt-file", str(steps), "--out-dir", str(b), "--model", "haiku", "--jobs", "1", "--budget-usd", "0.5"]
    code = ro.main(argv + [part for p in packets for part in ("--packet", str(p))])
    row = json.loads((b / "results.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    if case == "directory":
        assert "a directory is in the way" in row["error"]
        return
    assert first.read_text(encoding="utf-8") == "first packet", "the answer replaced a packet of this run"
    assert Path(row["answer"]).name.casefold() != first.name.casefold(), "the answer was given a packet's path"
    assert Path(row["answer"]).read_text(encoding="utf-8") == "the answer"
    assert code == 0
