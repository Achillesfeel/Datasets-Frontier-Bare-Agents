"""Offline tests for run_oneshot.py: one test for each reviewed fix, named by its id. No claude call.

Run with: python -m pytest -q test_fable_run_oneshot.py
"""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_oneshot as ro  # noqa: E402


@pytest.mark.skipif(not hasattr(sys, "set_int_max_str_digits"), reason="this Python has no integer digit limit")
def test_f045_oversized_integer_gives_a_warning():
    before = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(4300)
    try:
        warnings = []
        assert ro.parse_answer('{"status": "complete", "n": ' + "1" * 5000 + "}", warnings) is None
    finally:
        sys.set_int_max_str_digits(before)
    assert len(warnings) == 1
    assert warnings[0].startswith("answer rejected: ")
    assert "integer" in warnings[0]

    # A rejection by our own rules is still reported exactly once, with the same words.
    warnings = []
    assert ro.parse_answer('{"a": 1, "a": 2}', warnings) is None
    assert warnings == ["answer rejected: duplicate JSON key 'a'"]


def test_f047_unicode_line_separators_do_not_split_events():
    for newline in ("\n", "\r\n"):
        for code in (0x85, 0x2028, 0x2029):
            answer = "before" + chr(code) + "after"
            events = [
                {"type": "assistant", "message": {"content": [{"type": "text", "text": answer}]}},
                {"type": "result", "is_error": False, "result": answer, "total_cost_usd": 0.5},
            ]
            stdout = newline.join(json.dumps(e, ensure_ascii=False) for e in events) + newline
            assert chr(code) in stdout  # raw, not escaped
            text, result = ro.read_stream(stdout)
            assert text == answer, hex(code)
            assert result is not None and result["total_cost_usd"] == 0.5


def test_f048_earlier_answers_are_not_sent_as_packets(tmp_path, capsys):
    steps = tmp_path / "steps.md"
    steps.write_text("Summarise the packet.", encoding="utf-8")

    def planned(folder, *extra):
        code = ro.main(["--prompt-file", str(steps), "--packets-dir", str(folder), "--model", "haiku",
                        "--jobs", "2", "--budget-usd", "0.5", "--plan", *extra])
        assert code == 0
        return json.loads(capsys.readouterr().out)["packets"]

    # Answers written beside the packets by an earlier run with the same --out-dir.
    same = tmp_path / "same"
    same.mkdir()
    for name in ("a.md", "b.md", "a.answer.md", "b.answer.md"):
        (same / name).write_text("text", encoding="utf-8")
    assert planned(same, "--out-dir", str(same)) == 2

    # Answers in the default out dir, reached by a recursive glob.
    nested = tmp_path / "nested"
    answers = nested / "answers"
    answers.mkdir(parents=True)
    for path in (nested / "a.md", nested / "b.md", answers / "a.answer.md", answers / "b.answer.md"):
        path.write_text("text", encoding="utf-8")
    assert planned(nested, "--glob", "**/*.md") == 2

    # Answers can still be chosen on purpose as the packets of a next step.
    assert planned(answers) == 2
    assert planned(same, "--glob", "*.answer.md") == 2

    # A pattern that pathlib refuses is a usage error, not a traceback.
    with pytest.raises(SystemExit) as stopped:
        planned(same, "--glob", str(same / "*.md"))
    assert stopped.value.code == 2
    assert "bad --glob" in capsys.readouterr().err


def test_f049_utf16_packet_is_refused_before_any_spend(tmp_path, monkeypatch, capsys):
    sent = []

    def fake_run_tree(cmd, **kwargs):
        sent.append(kwargs["input"])
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(ro.bare, "run_tree", fake_run_tree)
    steps = tmp_path / "steps.md"
    steps.write_text("Summarise the packet.", encoding="utf-8")
    packet = tmp_path / "pack.md"
    out = tmp_path / "pack.answer.md"
    args = ["--prompt-file", str(steps), "--packet", str(packet), "--model", "haiku", "--budget-usd", "0.5", "--plan"]

    for bom, codec in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        packet.write_bytes(bom + "file a.py\n".encode(codec))
        row = ro.run_one(["claude"], {}, "Summarise.", packet, out, 1)
        assert sent == []
        assert not row["ok"] and row["cost_usd"] == 0 and row["cost_known"]
        assert "UTF-16" in row["error"]
        with pytest.raises(SystemExit) as stopped:
            ro.main(args)
        assert stopped.value.code == 2
        assert "UTF-16" in capsys.readouterr().err

    # A UTF-8 byte-order mark and a stray cp1252 byte are still accepted.
    packet.write_bytes(b"\xef\xbb\xbfcaf\xe9 notes\n")
    assert ro.main(args) == 0
    ro.run_one(["claude"], {}, "Summarise.", packet, out, 1)
    assert len(sent) == 1 and "notes" in sent[0]


def test_f053_synthetic_reply_is_a_failed_row(tmp_path, monkeypatch):
    packet = tmp_path / "pack.md"
    packet.write_text("some packet text", encoding="utf-8")

    def run(model, text, result_text):
        events = [
            {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": result_text, "num_turns": 1,
             "total_cost_usd": 0, "usage": {"input_tokens": 0, "output_tokens": 0}},
        ]
        proc = SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)
        monkeypatch.setattr(ro.bare, "run_tree", lambda *args, **kwargs: proc)
        return ro.run_one(["claude"], {}, "Do the steps.", packet, tmp_path / "pack.answer.md", 5)

    # A real model's answer is still accepted, even when it uses the same words.
    accepted = run("claude-haiku-4-5", "Prompt is too long", "Prompt is too long")
    assert accepted["ok"] is True
    assert not accepted.get("limit_hit")

    for result_text in ("Prompt is too long", ""):
        row = run("<synthetic>", "Prompt is too long", result_text)
        assert row["ok"] is False
        assert "split this packet in two" in row["error"]
        assert "Prompt is too long" in row["error"]
        # A packet that is too long is no usage limit: the flag stops the whole batch, so it must be False here.
        assert row["limit_hit"] is False

    # The CLI's own usage-limit message is a refusal that does stop the batch.
    row = run("<synthetic>", "You've hit your limit", "You've hit your limit")
    assert row["ok"] is False
    assert row["limit_hit"] is True


def test_f058_one_failing_packet_does_not_cancel_the_batch(tmp_path, monkeypatch, capsys):
    steps = tmp_path / "steps.txt"
    steps.write_text("Do it.", encoding="utf-8")
    packets = tmp_path / "packets"
    packets.mkdir()
    for name in ("a", "b", "c"):
        (packets / f"{name}.md").write_text("text", encoding="utf-8")
    out = tmp_path / "out"
    ran = []

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0
        return 0

    def fake_run_one(cmd, env, steps, packet, answer, *rest):
        ran.append(packet.name)
        if packet.name == "a.md":
            raise RuntimeError("agent broke")
        return {"packet": str(packet), "answer": str(answer), "ok": True, "cost_usd": 0.25, "cost_known": True,
                "seconds": 1, "input_tokens": 1, "output_tokens": 1}

    real_open, writes = Path.open, []

    def locked_open(self, *args, **kwargs):
        if self.name == "results.jsonl":
            writes.append(self)
            if len(writes) == 2:   # the row of b.md
                raise PermissionError("file is locked")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    monkeypatch.setattr(Path, "open", locked_open)
    code = ro.main(["--prompt-file", str(steps), "--packets-dir", str(packets), "--model", "haiku", "--jobs", "1",
                    "--budget-usd", "1", "--confirm-count", "3", "--out-dir", str(out)])

    assert code == 10
    assert ran == ["a.md", "b.md", "c.md"]
    rows = [json.loads(line) for line in (out / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(Path(r["packet"]).name, r["ok"]) for r in rows] == [("a.md", False), ("c.md", True)]
    assert "agent broke" in rows[0]["error"]
    err = capsys.readouterr().err
    assert "file is locked" in err and '"cost_usd": 0.25' in err
    assert "1/3 answered" in err
