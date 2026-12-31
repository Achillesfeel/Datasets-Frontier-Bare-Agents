"""Tests for run_oneshot.py. Offline."""
import argparse
import contextlib
import errno
import hashlib
import json
import os
import re
import subprocess
import sys
import types
import unicodedata
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

import run_oneshot
import run_oneshot as ro

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"


def test_cited_files_match_whole_paths_and_rationale_is_nonblank():
    def check(file, rationale="remove the unused line", packet="FILE src/inside.py\n1  x = 1\n"):
        edit = {"file": file, "start_line": 1, "end_line": 1, "replacement": "", "rationale": rationale}
        proof = {"file": file, "start_line": 1, "end_line": 1, "claim": "x is unused"}
        obj = {"status": "complete", "answer": "done", "evidence": [proof], "proposed_edits": [edit],
               "missing_context": [], "uncertainties": []}
        warnings = []
        return ro.check_contract(obj, packet, warnings), warnings

    # A piece of a word or path is not a file the packet names: a warning for each citation, never an error.
    for file in ("e", "py", "src", "side", "not/in/packet.py"):
        errors, warnings = check(file)
        assert errors == []
        assert len(warnings) == 2, file
        assert all(f"cites {file}, which the packet does not name" in w for w in warnings)

    # The real path is recognised in the usual ways a packet writes it.
    for packet in ("FILE src/inside.py\n1  x = 1\n", "src/inside.py:1: x = 1", "See `src/inside.py`.",
                   "The fault is in src/inside.py.", "--- a/src/inside.py\n", "./src/inside.py\n"):
        assert check("src/inside.py", packet=packet) == ([], []), packet

    # A blank rationale is an error wherever the file is.
    for file in ("src/inside.py", "not/in/packet.py"):
        for rationale in ("", "   "):
            assert check(file, rationale)[0] == ["proposed_edits[0].rationale must be a nonblank string"]


OBJ = {"status": "complete", "answer": "a", "evidence": [], "proposed_edits": [], "missing_context": [], "uncertainties": []}


@pytest.mark.parametrize("case", ["timeout", "empty", "too_big", "limit", "clean", "answer_blocked", "recovered_blocked"])
def test_no_stale_files_and_failed_write_keeps_cost(case, tmp_path, monkeypatch):
    steps, first, packet, out_dir = (tmp_path / n for n in ("steps.txt", "a.md", "x.md", "out"))
    for path in (steps, first, packet):
        path.write_text("some text", encoding="utf-8")
    out_dir.mkdir()
    out, saved = out_dir / "x.answer.md", out_dir / "x.recovered.json"
    out.write_text("old answer", encoding="utf-8")
    saved.write_text("{}", encoding="utf-8")
    blocked = {"answer_blocked": out, "recovered_blocked": saved}.get(case)

    def load_check(cmd, env, a, folder, say):
        a.probe_cost = 0
        if case == "empty":  # emptied after the command line was checked
            packet.write_text("", encoding="utf-8")
        return 0

    def run_tree(cmd, **kwargs):
        if case == "timeout":
            raise subprocess.TimeoutExpired(cmd, 5)
        if blocked:
            blocked.unlink(missing_ok=True)
            blocked.mkdir()  # writing a file here now raises OSError on every system
        text = {"limit": "usage limit", "recovered_blocked": f"Here it is: {json.dumps(OBJ)} Done."}.get(case, "new answer")
        result = {"type": "result", "is_error": case == "limit", "result": text, "num_turns": 1, "total_cost_usd": 0.5,
                  "usage": {"input_tokens": 10, "output_tokens": 40}}
        return SimpleNamespace(stdout=json.dumps(result), stderr="", returncode=0)

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "load_check", load_check)
    monkeypatch.setattr(ro, "LIMIT_PATTERN", re.compile("usage limit"))
    monkeypatch.setattr(ro.bare, "run_tree", run_tree)
    if case == "too_big":
        monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 1)
    args = ["--prompt-file", str(steps), "--model", "haiku", "--budget-usd", "1", "--jobs", "1", "--out-dir", str(out_dir)]
    for path in ([first, packet] if case == "limit" else [packet]):
        args += ["--packet", str(path)]
    ro.main(args + (["--contract"] if case == "recovered_blocked" else []))
    row = json.loads((out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert row["packet"] == str(packet) and row["ok"] is (case == "clean")
    if blocked:
        assert row["cost_usd"] == 0.5 and row["output_tokens"] == 40
        assert str(blocked) in row["error"]
    else:
        kept = case == "limit"   # a packet not started keeps its earlier paid answer; its row says ok false
        assert saved.exists() is kept, "stale recovered file"
        want = {"clean": "new answer", "limit": "old answer"}.get(case)
        assert (out.read_text(encoding="utf-8") if out.exists() else None) == want


@pytest.mark.parametrize("model, said, is_error, answer, subtype, expected", [
    ("claude-haiku", "", False, "", "success", "empty answer"),
    ("claude-haiku", "", False, " \n", "success", "empty answer"),
    ("<synthetic>", "", False, "", "success", "empty answer"),
    ("<synthetic>", "the agent broke", False, "", "success", "the agent broke"),
    ("claude-haiku", "", True, "the agent broke", "success", "the agent broke"),
    ("claude-haiku", "", True, "", "error_during_execution", "error_during_execution"),
])
def test_blank_answer_is_reported_as_empty(tmp_path, monkeypatch, model, said, is_error, answer, subtype, expected):
    events = [
        {"type": "assistant", "message": {"model": model, "content": [
            {"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": said}]}},
        {"type": "result", "is_error": is_error, "result": answer, "subtype": subtype, "num_turns": 1,
         "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 5}},
    ]
    stdout = "\n".join(json.dumps(event) for event in events)
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda *args, **kwargs: SimpleNamespace(stdout=stdout, stderr="", returncode=0))
    packet = tmp_path / "pack.md"
    packet.write_text("some packet", encoding="utf-8")

    row = ro.run_one(["claude"], {}, "Do the task.", packet, tmp_path / "pack.answer.md", 5)

    assert row["ok"] is False
    assert row["error"] == expected
    assert row["limit_hit"] is False


def test_earlier_run_files_are_never_packets(tmp_path):
    first = tmp_path / "b.md"
    first.write_text("packet b", encoding="utf-8")
    answers = tmp_path / "answers"
    answers.mkdir()
    for name in ("b.answer.md", "b.recovered.json", "probes.jsonl", "results.jsonl"):
        (answers / name).write_text("{}\n", encoding="utf-8")

    # A plain rerun, with the default glob and with recursive ones, sends only the source packet.
    for glob in ("*.md", "**/*.md", "**/*"):
        assert ro.packet_list(None, str(tmp_path), glob) == [first]

    # A new packet that sorts first moves the default output folder; the old answers are still not packets.
    new = tmp_path / "a" / "z.md"
    new.parent.mkdir()
    new.write_text("packet z", encoding="utf-8")
    for out_dir in (None, str(tmp_path / "elsewhere")):
        assert ro.packet_list(None, str(tmp_path), "**/*.md", out_dir) == [new, first]

    # Answers asked for on their own are still sent.
    assert ro.packet_list(None, str(answers), "*.md") == [answers / "b.answer.md"]

    # A file that only shares a log's name, outside a run's folder, is still a packet.
    log = tmp_path / "a" / "results.jsonl"
    log.write_text("{}\n", encoding="utf-8")
    assert ro.packet_list(None, str(tmp_path), "**/*") == [log, new, first]


def test_rows_carry_run_id(tmp_path, monkeypatch):
    steps = tmp_path / "steps.md"
    steps.write_text("Do the task.\n", encoding="utf-8")
    packets = tmp_path / "packets"
    packets.mkdir()
    for name in ("a.md", "b.md"):
        (packets / name).write_text("packet body\n", encoding="utf-8")
    state = {"ok": False}

    def fake_run_one(cmd, env, steps, packet, out, timeout, contract=False, accept_embedded=False):
        row = {"packet": str(packet), "answer": str(out), "ok": state["ok"], "cost_usd": 0.0, "cost_known": True,
               "seconds": 1.0, "input_tokens": 5, "output_tokens": 2}
        if not state["ok"]:
            row["error"] = "boom"
        return row

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0.0
        return 0

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude-fake")
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    argv = ["--prompt-file", str(steps), "--packets-dir", str(packets), "--model", "haiku", "--jobs", "2",
            "--budget-usd", "0.5"]

    assert ro.main(argv) == 10
    state["ok"] = True
    assert ro.main(argv) == 0

    lines = (packets / "answers" / "results.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert len(rows) == 4                                   # earlier rows are kept, not deleted or rewritten
    assert [r["ok"] for r in rows] == [False, False, True, True]
    ids = [r.get("run_id") for r in rows]
    assert all(isinstance(i, str) and i for i in ids), "every row must carry its run's id"
    assert ids[0] == ids[1] and ids[2] == ids[3]            # one id per run
    assert ids[0] != ids[2]                                 # stale ok:false rows can be told from the rerun


BASE = {"status": "complete", "answer": "done", "evidence": [], "proposed_edits": [],
        "missing_context": [], "uncertainties": []}


def test_blank_answer_is_a_contract_error():
    for blank in ("", "  \n\t"):
        errors = ro.check_contract(dict(BASE, answer=blank), "packet text", [])
        assert errors == ["answer must be a nonblank string"], errors
    # a real answer still passes, and an empty replacement (deletion) is still allowed
    assert ro.check_contract(dict(BASE), "packet text", []) == []
    edit = {"file": "a.py", "start_line": 1, "end_line": 2, "replacement": "", "rationale": "dead code"}
    assert ro.check_contract(dict(BASE, proposed_edits=[edit]), "see a.py here", []) == []
    # a wrong type is still reported once, as a type error only
    errors = ro.check_contract(dict(BASE, answer=None), "packet text", [])
    assert errors == ["field 'answer' must be a string, got NoneType"], errors


def test_non_utf8_packet_warns_in_row(tmp_path, monkeypatch):
    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}},
              {"type": "result", "is_error": False, "result": "done", "num_turns": 1, "total_cost_usd": 0.5,
               "usage": {"input_tokens": 10, "output_tokens": 4}}]
    sent = []

    def fake_run_tree(cmd, input=None, **kwargs):
        sent.append(input)
        return SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)

    monkeypatch.setattr(ro.bare, "run_tree", fake_run_tree)
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)

    bad = tmp_path / "ansi.md"
    bad.write_bytes(b"price list: caf\xe9 \x805\n")   # Windows-1252, not UTF-8
    row = ro.run_one(["claude"], {}, "Summarise.", bad, tmp_path / "ansi.answer.md", 5)
    assert row["ok"] is True and "\ufffd" in sent[0]   # still sent, as before
    assert len(row.get("warnings", [])) == 1, "a packet that is not UTF-8 was sent damaged with no warning in its row"
    assert "not valid UTF-8" in row["warnings"][0] and ": 2 byte sequence" in row["warnings"][0]

    good = tmp_path / "utf8.md"
    good.write_bytes("a real \ufffd, caf\u00e9 \u20ac5\n".encode("utf-8"))
    row = ro.run_one(["claude"], {}, "Summarise.", good, tmp_path / "utf8.answer.md", 5)
    assert row["ok"] is True and "warnings" not in row


USAGE = {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 4}


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def said(model, text):
    return {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]}}


def result(is_error, text):
    return {"type": "result", "is_error": is_error, "result": text, "num_turns": 1, "total_cost_usd": 0, "usage": USAGE}


def test_cli_error_text_is_not_saved_as_answer(tmp_path, monkeypatch):
    packet = tmp_path / "a.md"
    packet.write_text("packet body", encoding="utf-8")
    out = tmp_path / "a.answer.md"
    limit = "You've hit your limit"
    streams = [stream(said("<synthetic>", limit), result(True, limit)),
               stream(result(True, "Prompt is too long")),
               stream(said("claude-x", "real answer"), result(False, "real answer"))]
    monkeypatch.setattr(ro.bare, "run_tree", lambda *args, **kwargs: types.SimpleNamespace(
        stdout=streams.pop(0), stderr="", returncode=1))

    out.write_text("good answer", encoding="utf-8")
    row = ro.run_one(["claude"], {}, "steps", packet, out, 5)
    assert row["ok"] is False and limit in row["error"]
    assert out.read_text(encoding="utf-8") == "good answer"   # the CLI's sentence did not replace it
    assert "answer_bytes" not in row

    out.unlink()
    row = ro.run_one(["claude"], {}, "steps", packet, out, 5)
    assert row["ok"] is False and "too long" in row["error"].lower()
    assert not out.exists()

    row = ro.run_one(["claude"], {}, "steps", packet, out, 5)   # a model's own text is still kept
    assert out.read_text(encoding="utf-8") == "real answer"
    assert row["answer_bytes"] == len("real answer")


def test_incomplete_answer_reports_failed_write(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    out = tmp_path / "p.answer.md"
    out.mkdir()   # writing the answer to a directory fails with an OSError on every platform
    events = [
        {"type": "assistant", "message": {"stop_reason": "max_tokens",
                                          "content": [{"type": "text", "text": "a partial answer"}]}},
        {"type": "result", "is_error": False, "result": "a partial answer", "num_turns": 1,
         "total_cost_usd": 0.5, "stop_reason": "max_tokens",
         "usage": {"input_tokens": 10, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                   "output_tokens": 40}},
    ]
    stdout = "\n".join(json.dumps(e) for e in events)
    proc = types.SimpleNamespace(stdout=stdout, stderr="", returncode=0)
    monkeypatch.setattr(ro.bare, "run_tree", lambda *args, **kwargs: proc)
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)

    row = ro.run_one(["claude"], {}, "Do the task.", packet, out, 30)

    assert row["ok"] is False
    assert "answer_bytes" not in row
    assert "incomplete answer (max_tokens, exit 0)" in row["error"]
    assert "cannot write the answer" in row["error"]


def test_out_dir_that_is_a_file_gives_message_and_exit_code(tmp_path, monkeypatch, capsys):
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


def test_usage_limit_keeps_earlier_answers_of_packets_not_started(tmp_path, monkeypatch):
    packets = []
    answers = tmp_path / "answers"
    answers.mkdir()
    for name in ("a", "b", "c"):
        p = tmp_path / f"{name}.md"
        p.write_text("packet body\n", encoding="utf-8")
        packets.append(p)
        (answers / f"{name}.answer.md").write_text("old paid answer", encoding="utf-8")
    (answers / "b.recovered.json").write_text("{}", encoding="utf-8")
    sent = []

    def fake_run_one(cmd, env, steps, packet, out, timeout, contract=False, accept_embedded=False):
        sent.append(packet.name)
        return {"packet": str(packet), "answer": str(out), "ok": False, "error": "usage limit reached",
                "limit_hit": True, "cost_usd": 0, "cost_known": True}

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0
        return 0

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro.bare, "worker_env", lambda names: {})
    monkeypatch.setattr(ro.bare, "exit_on_signals", contextlib.nullcontext)
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    a = argparse.Namespace(out_dir=None, pass_env=[], max_output_tokens=32000, model="haiku", budget_usd=0.5,
                           effort=None, contract=False, accept_embedded_json=False, timeout=900)

    code = ro.launch(a, packets, "steps", 1, 1.6)

    assert code == 11
    assert sent == ["a.md"]
    assert not (answers / "a.answer.md").exists()   # the packet that was started is still cleared
    assert (answers / "b.answer.md").read_text(encoding="utf-8") == "old paid answer"
    assert (answers / "b.recovered.json").exists()
    assert (answers / "c.answer.md").read_text(encoding="utf-8") == "old paid answer"
    rows = [json.loads(line) for line in (answers / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 3
    assert [r["ok"] for r in rows] == [False, False, False]
    assert rows[1]["error"] == "not started: usage limit"


class Pipe:
    broken = False

    def write(self, text):
        if self.broken:
            raise BrokenPipeError(32, "Broken pipe")
        return len(text)

    def flush(self):
        if self.broken:
            raise BrokenPipeError(32, "Broken pipe")


def test_closed_stderr_does_not_cancel_packets(tmp_path, monkeypatch):
    packets = []
    for i in range(3):
        p = tmp_path / f"p{i}.md"
        p.write_text("packet body\n", encoding="utf-8")
        packets.append(p)
    pipe = Pipe()

    def fake_run_one(cmd, env, steps, packet, out, timeout, contract=False, accept_embedded=False):
        pipe.broken = True   # the reader of stderr goes away while the batch is running
        return {"packet": str(packet), "answer": str(out), "ok": True, "seconds": 1.0, "input_tokens": 10,
                "output_tokens": 5, "cost_usd": 0.1, "cost_known": True}

    def fake_load_check(cmd, env, a, out_dir, say):
        a.probe_cost = 0.0
        return 0

    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro.bare, "worker_env", lambda names: {})
    monkeypatch.setattr(ro.bare, "exit_on_signals", contextlib.nullcontext)
    monkeypatch.setattr(ro, "load_check", fake_load_check)
    monkeypatch.setattr(ro, "run_one", fake_run_one)
    monkeypatch.setattr(sys, "stderr", pipe)
    out_dir = tmp_path / "out"
    a = argparse.Namespace(out_dir=str(out_dir), pass_env=[], max_output_tokens=100, model="haiku", budget_usd=0.5,
                           effort=None, contract=False, timeout=5, accept_embedded_json=False)

    code = ro.launch(a, packets, "steps", 1, 2.0)

    rows = [json.loads(line) for line in (out_dir / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert code == 0
    assert len(rows) == 3 and all(r["ok"] for r in rows)


@pytest.mark.skipif(not hasattr(sys, "set_int_max_str_digits"), reason="this Python has no integer digit limit")
def test_oversized_integer_gives_a_warning():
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


def test_unicode_line_separators_do_not_split_events():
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


def test_earlier_answers_are_not_sent_as_packets(tmp_path, capsys):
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


def test_utf16_packet_is_refused_before_any_spend(tmp_path, monkeypatch, capsys):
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


def test_synthetic_reply_is_a_failed_row(tmp_path, monkeypatch):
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


def test_one_failing_packet_does_not_cancel_the_batch(tmp_path, monkeypatch, capsys):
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


NFD = "cafe\u0301.py"   # as a macOS file listing writes it
NFC = "caf\u00e9.py"    # as a model usually cites it


def answer(cited):
    return {"status": "complete", "answer": "done",
            "evidence": [{"claim": "it is there", "file": cited, "start_line": 1, "end_line": 2}],
            "proposed_edits": [], "missing_context": [], "uncertainties": []}


def test_decomposed_name_matches_composed_citation():
    assert NFD != NFC
    for in_packet, cited in ((NFD, NFC), (NFC, NFD)):
        packet = f"File: {in_packet}\n1  print('hello')\n2  print('bye')\n"
        assert ro.names_file(packet, cited)
        warnings = []
        assert ro.check_contract(answer(cited), packet, warnings) == []
        assert warnings == []
    packet = f"File: {NFD}\n1  print('hello')\n"
    assert not ro.names_file(packet, "cafe.py")   # a different name is still not matched
    warnings = []
    assert ro.check_contract(answer("other.py"), packet, warnings) == []
    assert warnings == ["evidence cites other.py, which the packet does not name; check it by hand"]


APPLEDOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        " + b"\x00" * 16 + b"com.apple.quarantine"


def test_macos_companion_files_are_not_packets(tmp_path):
    (tmp_path / "pack.md").write_text("real packet\n", encoding="utf-8")
    (tmp_path / "._pack.md").write_bytes(APPLEDOUBLE)
    (tmp_path / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1" + b"\x00" * 32)
    (tmp_path / "._notes.md").write_text("a real text packet with an odd name\n", encoding="utf-8")

    default = [p.name for p in ro.packet_list(None, str(tmp_path), "*.md")]
    assert "._pack.md" not in default, "the AppleDouble companion was taken as a packet"
    assert default == ["._notes.md", "pack.md"]

    everything = [p.name for p in ro.packet_list(None, str(tmp_path), "*")]
    assert ".DS_Store" not in everything and "._pack.md" not in everything
    assert everything == ["._notes.md", "pack.md"]


class Typed(type(Path())):
    """A path that compares by its exact spelling, as PosixPath does on macOS."""

    def __eq__(self, other):
        return str(self) == str(other)

    def __hash__(self):
        return hash(str(self))


def test_out_dir_typed_in_other_case(tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / "answers").mkdir(parents=True)
    (work / "p.md").write_text("packet", encoding="utf-8")
    (work / "answers" / "p.answer.md").write_text("old answer", encoding="utf-8")
    typed = work / "Answers"
    if not typed.exists():
        pytest.skip("needs a file system that ignores case, as macOS and Windows have by default")

    # macOS: resolve() keeps the spelling the user typed, and paths compare case-sensitively
    monkeypatch.setattr(Path, "resolve", lambda self, strict=False: Typed(os.path.abspath(self)))

    got = ro.packet_list(None, str(work), "**/*.md", str(typed))

    assert [p.name for p in got] == ["p.md"]


def test_composed_and_decomposed_stems_get_distinct_answers():
    composed = unicodedata.normalize("NFC", "r\u00e9sum\u00e9")
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed  # different strings, one file name on APFS or HFS+
    packets = [Path("one") / (composed + ".md"), Path("two") / (decomposed + ".md")]
    names = ro.answer_names(packets)
    assert len(names) == 2
    # What a normalization-insensitive, case-insensitive volume sees: both names must stay distinct.
    on_disk = {unicodedata.normalize("NFC", n).lower() for n in names.values()}
    assert len(on_disk) == 2, f"both packets would write one answer file: {sorted(names.values())}"
    assert all(n.endswith(".answer.md") for n in names.values())
    # A lone packet keeps its plain name.
    assert ro.answer_names([packets[0]])[packets[0]] == composed + ".answer.md"


def test_missing_claude_gives_error_row(tmp_path):
    packet = tmp_path / "p.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    out = tmp_path / "p.answer.md"
    # A real launch of an executable that does not exist: the operating system refuses it with an OSError.
    cmd = [str(tmp_path / "no-such-claude"), "-p"]
    row = ro.run_one(cmd, dict(os.environ), "Do the task.", packet, out, 30)
    assert row["ok"] is False
    assert row["error"].startswith("cannot run claude:")
    assert row["packet"] == str(packet)
    assert not out.exists()


def test_answer_written_without_write_text_newline(tmp_path, monkeypatch):
    def write_text_39(self, data, encoding=None, errors=None):   # Path.write_text as it is before Python 3.10
        with self.open(mode="w", encoding=encoding, errors=errors) as f:
            return f.write(data)

    events = [{"type": "assistant", "message": {"content": [{"type": "text", "text": "line one\nline two\n"}]}},
              {"type": "result", "is_error": False, "result": "line one\nline two\n", "num_turns": 1,
               "total_cost_usd": 0.5, "usage": {"input_tokens": 10, "output_tokens": 4}}]
    stdout = "\n".join(json.dumps(e) for e in events)
    packet = tmp_path / "p.md"
    packet.write_bytes(b"the packet")
    out = tmp_path / "p.answer.md"
    monkeypatch.setattr(Path, "write_text", write_text_39)
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: SimpleNamespace(stdout=stdout, stderr="", returncode=0))
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)

    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 5)

    assert row["ok"] is True, row
    assert row["answer_bytes"] == 18
    assert out.read_bytes() == b"line one\nline two\n"


def refuser(tmp_path, monkeypatch, capsys):
    """Return refusal(*packets): what packet_inputs writes when it refuses them, or "" when it accepts them."""
    steps = tmp_path / "steps.md"
    steps.write_text("Summarise the packet.\n", encoding="utf-8")

    def refusal(*paths):
        argv = ["--prompt-file", str(steps), "--model", "haiku", "--jobs", "2", "--budget-usd", "0.5"]
        for path in paths:
            argv += ["--packet", str(path)]
        ap, a, _ = ro.arguments(argv)
        try:
            ro.packet_inputs(ap, a)
        except SystemExit as exc:
            assert exc.code == 2
            return capsys.readouterr().err
        return ""

    # macOS: resolve() keeps the letter case as typed, and paths compare case-sensitively (Windows paths do not).
    monkeypatch.setattr(Path, "resolve",
                        lambda self, strict=False: PurePosixPath(os.path.abspath(self).replace(os.sep, "/")))
    return refusal


def test_one_file_under_two_spellings_is_a_duplicate(tmp_path, monkeypatch, capsys):
    first, second = tmp_path / "Pack.md", tmp_path / "pack.md"
    first.write_text("packet body\n", encoding="utf-8")
    if not second.is_file():   # only this check needs such a disk; the ones below run everywhere
        pytest.skip("needs a case-insensitive file system, as on macOS or Windows")
    assert "duplicate packet path" in refuser(tmp_path, monkeypatch, capsys)(first, second)


def test_hard_links_are_two_packets_and_a_directory_is_named_as_such(tmp_path, monkeypatch, capsys):
    refusal = refuser(tmp_path, monkeypatch, capsys)
    # Two hard links are two directory entries: still accepted, even when the names differ only by case.
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    link_a, link_b = tmp_path / "one" / "a.md", tmp_path / "two" / "A.md"
    link_a.write_text("linked body\n", encoding="utf-8")
    os.link(link_a, link_b)
    assert refusal(link_a, link_b) == ""

    # A directory takes the same branch as a pipe: it exists but is not a regular file.
    err = refusal(tmp_path / "one")
    assert "not a regular file" in err and "no such packet" not in err
    assert "no such packet" in refusal(tmp_path / "absent.md")


def test_missing_cli_message_explains_alias_and_short_path(tmp_path, monkeypatch, capsys):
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


def test_unusable_answers_folder_is_refused_before_the_probe(tmp_path, monkeypatch, capsys):
    answers = tmp_path / "answers"
    answers.mkdir()
    packet = tmp_path / "pack.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    a = argparse.Namespace(out_dir=None, pass_env=[], max_output_tokens=100, model="haiku", budget_usd=0.5,
                           effort=None, contract=False, timeout=10, accept_embedded_json=False)
    probes = []
    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "probe", lambda *args: probes.append(1) or {"error": "stop here", "cost_usd": 0.1})

    real_open, real_stat, real_lstat = Path.open, Path.stat, Path.lstat

    def deny(self, mode="r", *args, **kwargs):   # an existing folder that is read-only or root-owned
        if self.parent == answers and mode != "r":
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real_open(self, mode, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", deny)
        try:
            code = ro.launch(a, [packet], "Summarise.", 1, 0.6)
        except PermissionError:
            code = "traceback"
    err = capsys.readouterr().err
    assert (code, probes) == (2, [])
    assert "cannot use" in err and "Permission denied" in err and "--out-dir" in err

    def altered(st, index, value):
        fields = list(st)[:10]
        fields[index] = value
        return os.stat_result(fields)

    def shared_stat(self, **kwargs):   # the packet's folder looks like /tmp
        st = real_stat(self, **kwargs)
        return altered(st, 0, st.st_mode | 0o1002) if self == tmp_path else st

    monkeypatch.setattr(Path, "stat", shared_stat)
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    for owner, expected, paid in ((4242, 2, 0), (1000, 12, 1)):   # another user's folder, then one's own
        monkeypatch.setattr(Path, "lstat", lambda self, o=owner: altered(real_lstat(self), 4, o))
        assert ro.launch(a, [packet], "Summarise.", 1, 0.6) == expected
        assert len(probes) == paid
    assert sorted(p.name for p in answers.iterdir()) == ["probes.jsonl", "run.lock"]


def test_composed_and_decomposed_names_get_distinct_answer_files():
    composed = Path("a") / "caf\u00e9.md"       # e with acute as one code point (NFC)
    decomposed = Path("b") / "cafe\u0301.md"    # e followed by a combining acute (NFD)
    assert composed.stem != decomposed.stem
    names = ro.answer_names([composed, decomposed])
    # macOS treats both spellings as one file name, so the two answers must not share it
    on_disk = {unicodedata.normalize("NFC", n).casefold() for n in names.values()}
    assert len(on_disk) == 2, names
    assert names[composed] == "caf\u00e9.answer.md"
    assert names[decomposed] == "cafe\u0301-2.answer.md"
    # case-only twins stay numbered, and unrelated names stay as they were
    plain = ro.answer_names([Path("a") / "Readme.md", Path("b") / "readme.md", Path("c") / "notes.md"])
    assert list(plain.values()) == ["Readme.answer.md", "readme-2.answer.md", "notes.answer.md"]


@pytest.mark.parametrize("case", ["other_spelling", "directory"])
def test_answer_path_is_not_a_packet(tmp_path, monkeypatch, case):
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


@pytest.mark.parametrize("leftover, pattern", [
    ("probes.jsonl", "**/*"),
    ("old.answer.md", "**/*.md"),
    ("old.recovered.json", "**/*"),
])
def test_default_out_dir_leftovers_are_not_packets(tmp_path, leftover, pattern):
    first = tmp_path / "0" / "z.answer.md"   # a packet whose name looks like an output
    second = tmp_path / "a" / "c.md"
    old = tmp_path / "0" / "answers" / leftover   # an interrupted run: not both logs yet
    for path in (first, second, old):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("text\n", encoding="utf-8")

    packets = run_oneshot.packet_list(None, str(tmp_path), pattern)

    assert packets == [first, second]
    # launch() derives its default out dir from the first packet
    assert packets[0].parent / "answers" == old.parent


PROBE_USAGE = {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 1}
GOOD = {"type": "result", "is_error": False, "result": "the answer", "num_turns": 1, "total_cost_usd": 0.1, "usage": PROBE_USAGE}


def reply_with(monkeypatch, result: dict, stderr: str = "", code: int = 0) -> None:
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda cmd, **kw: SimpleNamespace(stdout=json.dumps(result), stderr=stderr, returncode=code))


def batch(tmp_path, monkeypatch, count: int = 1) -> tuple[list[str], Path, list[Path]]:
    """(argv, out dir, packets) for main() with the probe passed and no real claude."""
    packets_dir, out, steps = tmp_path / "packets", tmp_path / "out", tmp_path / "steps.md"
    packets_dir.mkdir()
    steps.write_text("Do it.", encoding="utf-8")
    packets = [packets_dir / f"p{i}.md" for i in range(count)]
    for p in packets:
        p.write_text("a packet", encoding="utf-8")
    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro.bare, "worker_env", lambda names: {})
    monkeypatch.setattr(ro.bare, "exit_on_signals", contextlib.nullcontext)
    monkeypatch.setattr(ro, "load_check", lambda cmd, env, args, out_dir, say: setattr(args, "probe_cost", 0.0) or 0)
    reply_with(monkeypatch, GOOD)
    argv = ["--prompt-file", str(steps), "--out-dir", str(out), "--model", "haiku", "--jobs", "1", "--budget-usd", "0.5"]
    return argv + [part for p in packets for part in ("--packet", str(p))], out, packets


def rows_of(out: Path) -> list[dict]:
    return [json.loads(line) for line in (out / "results.jsonl").read_text(encoding="utf-8").split("\n") if line]


# a .cmd shim is run through cmd.exe, which cuts the command line at a newline and reads " % & | itself.

@pytest.mark.parametrize("system", ["line one\nline two", "line one\r\nline two", 'say "hi" & calc', "show %USERPROFILE%",
                                    "a&b", "a|b", "a>b", "a<b", "a^b"])
def test_cmd_shim_refuses_a_system_prompt_cmd_exe_would_reparse(monkeypatch, system):
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\Users\me\AppData\Roaming\npm\claude.CMD")
    with pytest.raises(ValueError, match="system prompt"):
        ro.oneshot_cmd("haiku", 0.5, None, system)


def test_own_prompts_pass_through_a_shim_and_an_exe_takes_any_prompt(monkeypatch):
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\npm\claude.cmd")
    for system in (ro.DEFAULT_SYSTEM, ro.CONTRACT_SYSTEM):
        cmd = ro.oneshot_cmd("haiku", 0.5, None, system)
        assert cmd[0] == r"C:\npm\claude.cmd" and cmd[cmd.index("--system-prompt") + 1] == system
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\bin\claude.exe")
    cmd = ro.oneshot_cmd("haiku", 0.5, None, 'two\nlines, "quoted" & 100%')   # CreateProcess quoting holds for an .exe
    assert cmd[cmd.index("--system-prompt") + 1] == 'two\nlines, "quoted" & 100%'


# already dealt with in packet_inputs; kept as a guard.

@pytest.mark.parametrize("glob", [
    "", "/data/*.md",
    pytest.param("C:\\packets\\*.md", marks=pytest.mark.skipif(os.name != "nt", reason="elsewhere this is a relative pattern that matches nothing"))])
def test_bad_glob_is_a_usage_error(tmp_path, monkeypatch, capsys, glob):
    argv, _, packets = batch(tmp_path, monkeypatch)
    argv = argv[:argv.index("--packet")] + ["--packets-dir", str(packets[0].parent), "--glob", glob]
    with pytest.raises(SystemExit) as stopped:
        ro.main(argv)
    assert stopped.value.code == 2 and "bad --glob" in capsys.readouterr().err


# the probe's budget was set to the probe figure even when the caller allowed one agent less.

@pytest.mark.parametrize("given,most", [("0.001", 0.001), ("1", ro.bare.ONESHOT_PROBE_USD), ("0.05", 0.05)])
def test_probe_never_gets_more_than_the_agent_budget(monkeypatch, given, most):
    seen = []
    monkeypatch.setattr(ro.bare, "probe", lambda pcmd, **kw: seen.append(pcmd) or {"input_tokens": 5, "cost_usd": 0.0})
    ro.probe(["claude", "--max-budget-usd", given, "--model", "haiku"], {}, 30)
    sent = seen[0][seen[0].index("--max-budget-usd") + 1]
    assert float(sent) == most, f"the probe may spend ${sent}, the agent ${given}"


# a packet too large for any agent was read whole (twice) before its size was looked at.

def test_oversized_packet_is_refused_by_its_size_without_being_read(tmp_path, monkeypatch):
    packet, out = tmp_path / "huge.log", tmp_path / "huge.answer.md"
    packet.write_bytes(b"x" * 300)
    monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 100)

    def no_memory(self, *args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(Path, "read_text", no_memory)
    monkeypatch.setattr(Path, "read_bytes", no_memory)
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: pytest.fail("the packet was sent"))
    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 30)
    assert row["ok"] is False and "cannot fit in one agent" in row["error"]
    assert row["cost_usd"] == 0 and row["cost_known"] is True


def test_packet_at_the_limit_is_still_sent(tmp_path, monkeypatch):
    packet, out = tmp_path / "p.md", tmp_path / "p.answer.md"
    packet.write_bytes(b"x" * 80)
    monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 100)
    reply_with(monkeypatch, GOOD)
    assert ro.run_one(["claude"], {}, "Do it.", packet, out, 30)["ok"] is True


# open("w") emptied the earlier answer before the new one was safely written.

def test_failed_write_leaves_the_earlier_answer_whole(tmp_path, monkeypatch):
    packet, folder = tmp_path / "p.md", tmp_path / "answers"
    folder.mkdir()
    out = folder / "p.answer.md"
    packet.write_text("a packet", encoding="utf-8")
    out.write_text("the earlier paid answer", encoding="utf-8")
    reply_with(monkeypatch, GOOD)
    real_open = Path.open

    class DiskFull:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.handle.close()

        def write(self, text):
            raise OSError(28, "No space left on device")

    def full_disk(self, mode="r", *args, **kwargs):   # the file is really opened, so a truncating open still truncates
        handle = real_open(self, mode, *args, **kwargs)
        return DiskFull(handle) if "w" in mode and self.parent == folder else handle

    monkeypatch.setattr(Path, "open", full_disk)
    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 30)
    monkeypatch.undo()
    assert row["ok"] is False and "cannot write the answer" in row["error"]
    assert out.read_text(encoding="utf-8") == "the earlier paid answer", "the earlier answer was emptied"
    assert [p.name for p in folder.iterdir()] == ["p.answer.md"], "a half-written file was left behind"


def test_a_locked_answer_file_keeps_the_paid_answer(tmp_path, monkeypatch):
    packet, folder = tmp_path / "p.md", tmp_path / "answers"
    folder.mkdir()
    out = folder / "p.answer.md"
    packet.write_text("a packet", encoding="utf-8")
    out.write_text("the earlier answer", encoding="utf-8")
    reply_with(monkeypatch, GOOD | {"result": "the new paid answer"})

    def locked(src, dst):
        raise PermissionError(13, "The process cannot access the file", str(dst))

    monkeypatch.setattr(ro.os, "replace", locked)
    monkeypatch.setattr(ro.time, "sleep", lambda s: None)
    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 30)
    kept = [p for p in folder.iterdir() if p != out]
    assert [p.read_text(encoding="utf-8") for p in kept] == ["the new paid answer"], "the paid answer was deleted"
    assert row["ok"] is False and str(kept[0]) in row["error"], "the row does not say where the answer is"
    assert out.read_text(encoding="utf-8") == "the earlier answer"


def test_a_kept_part_file_is_not_sent_as_a_packet(tmp_path):
    answers = tmp_path / "answers"
    answers.mkdir()
    (tmp_path / "p.md").write_text("a packet", encoding="utf-8")
    (tmp_path / "own.part").write_text("a packet of the user's", encoding="utf-8")
    ro.part_path(answers / "p.answer.md").write_text("a kept answer", encoding="utf-8")
    assert [p.name for p in ro.packet_list(None, str(tmp_path), "**/*")] == ["own.part", "p.md"]


def test_good_write_replaces_the_answer_and_leaves_nothing_else(tmp_path, monkeypatch):
    packet, folder = tmp_path / "p.md", tmp_path / "answers"
    folder.mkdir()
    out = folder / "p.answer.md"
    packet.write_text("a packet", encoding="utf-8")
    out.write_text("the earlier paid answer", encoding="utf-8")
    reply_with(monkeypatch, GOOD | {"result": "line one\nline two"})
    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 30)
    assert row["ok"] is True and out.read_bytes() == b"line one\nline two"
    assert [p.name for p in folder.iterdir()] == ["p.answer.md"]


# a limit was looked for only in the first 300 characters of an error result, and not at all in an incomplete answer.

def test_limit_wording_past_300_characters_stops_the_run(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    message = "The request could not be completed. " + "detail " * 60 + "You have hit your usage limit."
    assert message.index("usage limit") > 300
    reply_with(monkeypatch, GOOD | {"is_error": True, "result": message}, code=1)
    row = ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)
    assert row["ok"] is False and row["limit_hit"] is True


def test_incomplete_answer_reports_a_limit_from_stderr(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    reply_with(monkeypatch, GOOD, stderr="Claude usage limit reached. Your limit will reset at 9pm.", code=1)
    row = ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)
    assert "incomplete answer" in row["error"] and row["limit_hit"] is True


def test_plain_failures_are_not_limits(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    reply_with(monkeypatch, GOOD | {"stop_reason": "max_tokens"})
    assert ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)["limit_hit"] is False
    reply_with(monkeypatch, GOOD | {"is_error": True, "result": "Prompt is too long"}, code=1)
    assert ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)["limit_hit"] is False


# --plan read every packet again with no handler, so a packet that went away gave a traceback.

def test_plan_reports_a_packet_it_cannot_read(tmp_path, monkeypatch, capsys):
    argv, _, packets = batch(tmp_path, monkeypatch)
    real_read = Path.read_text

    def locked(self, *args, **kwargs):
        if self == packets[0]:
            raise PermissionError(13, "The process cannot access the file", str(self))
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", locked)
    code = ro.main(argv + ["--plan"])
    said = capsys.readouterr()
    assert code == 2 and "cannot read a packet" in said.err and said.out == ""


def test_plan_sizes_an_oversized_packet_without_reading_it(tmp_path, monkeypatch, capsys):
    argv, _, packets = batch(tmp_path, monkeypatch)
    packets[0].write_bytes(b"x" * 300)
    monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 100)
    real_read = Path.read_text

    def no_memory(self, *args, **kwargs):
        if self == packets[0]:
            raise MemoryError
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", no_memory)
    code = ro.main(argv + ["--plan"])
    plan = json.loads(capsys.readouterr().out)
    assert code == 10 and plan["too_large"] == ["p0.md"] and plan["prompt_bytes"] > 200


# a probes.jsonl that could not be written hid the paid probe's cost and its error behind a traceback.

@pytest.mark.parametrize("check,code", [({"input_tokens": 5, "cost_usd": 0.01}, 2),
                                        ({"error": "probe worker failed: boom", "limit_hit": True, "cost_usd": 0.01}, 11)])
def test_unwritable_probe_log_still_reports_the_probe(tmp_path, monkeypatch, check, code):
    (tmp_path / "probes.jsonl").mkdir()   # opening it for append fails, as a locked or full file does
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: dict(check))
    said = []
    args = SimpleNamespace(timeout=30)
    assert ro.load_check(["claude"], {}, args, tmp_path, said.append) == code
    assert args.probe_cost == 0.01 and "probe cost $0.010000" in said
    assert any("probes.jsonl" in line for line in said), "the failed log write was not mentioned"
    if "error" in check:
        assert check["error"] in said


# a row appended after a half-written line was glued to it, and neither could be parsed.

def test_row_after_a_half_written_line_starts_on_its_own_line(tmp_path, monkeypatch):
    argv, out, _ = batch(tmp_path, monkeypatch)
    out.mkdir()
    (out / "results.jsonl").write_bytes(b'{"packet": "earlier.md", "ok": true}\n{"packet": "torn.md", "answ')
    assert ro.main(argv) == 0
    lines = (out / "results.jsonl").read_text(encoding="utf-8").split("\n")
    assert lines[1] == '{"packet": "torn.md", "answ', "the torn line must be left as it was"
    assert json.loads(lines[2])["ok"] is True and lines[3:] == [""]


def test_whole_file_gets_no_blank_line(tmp_path, monkeypatch):
    argv, out, _ = batch(tmp_path, monkeypatch, count=2)
    assert ro.main(argv) == 0
    text = (out / "results.jsonl").read_text(encoding="utf-8")
    assert text.endswith("\n") and "" not in text.split("\n")[:-1] and len(rows_of(out)) == 2


# an error in a job's bookkeeping reached future.result() and cancelled every queued packet without a row.

def test_progress_line_error_does_not_cancel_the_other_packets(tmp_path, monkeypatch):
    argv, out, packets = batch(tmp_path, monkeypatch, count=3)
    monkeypatch.setattr(ro, "run_one", lambda cmd, env, steps, packet, answer, *rest: {
        "packet": str(packet), "answer": str(answer), "ok": True, **ro.receipt({}, []), "seconds": None})   # no usage block
    assert ro.main(argv) == 0
    assert [row["packet"] for row in rows_of(out)] == [str(p) for p in packets]


def test_link_loop_at_an_earlier_answer_is_one_failed_row(tmp_path, monkeypatch):
    argv, out, packets = batch(tmp_path, monkeypatch, count=2)

    class Loop:
        def resolve(self):
            raise RuntimeError("Symlink loop from 'p0.recovered.json'")   # what Path.resolve raises up to Python 3.12

    real = ro.recovered_path
    monkeypatch.setattr(ro, "recovered_path", lambda path: Loop() if path.name == "p0.answer.md" else real(path))
    assert ro.main(argv) == 10
    first, second = rows_of(out)
    assert first["ok"] is False and "cannot clear the earlier answer" in first["error"] and "Symlink loop" in first["error"]
    assert second["ok"] is True and second["packet"] == str(packets[1])


# Sent back: the refusal was raised below main() with no handler, so it reached the user as a traceback.

@pytest.mark.parametrize("extra", [[], ["--plan"], ["--contract"], ["--contract", "--plan"]])
def test_refusal_is_a_usage_error_from_main_with_and_without_plan(tmp_path, monkeypatch, capsys, extra):
    argv, out, _ = batch(tmp_path, monkeypatch)
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\npm\claude.cmd")
    monkeypatch.setattr(ro, "DEFAULT_SYSTEM", "You are careful.\nAnswer in full.")   # as a later edit to either prompt would
    monkeypatch.setattr(ro, "CONTRACT_SYSTEM", 'Hand back "one" object & stop.')
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: pytest.fail("an agent was started"))
    with pytest.raises(SystemExit) as stopped:
        ro.main(argv + extra)
    said = capsys.readouterr()
    assert stopped.value.code == 2 and "the system prompt holds a line break" in said.err and said.out == ""
    assert not out.exists(), "a refused run must write nothing"


def test_plan_and_run_still_work_through_a_shim_with_the_real_prompts(tmp_path, monkeypatch, capsys):
    argv, out, _ = batch(tmp_path, monkeypatch)
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\npm\claude.cmd")
    assert ro.main(argv + ["--plan"]) == 0 and json.loads(capsys.readouterr().out)["packets"] == 1
    assert ro.main(argv) == 0 and rows_of(out)[0]["ok"] is True


# Sent back: the limit detector reads the CLI's error channels only, so an answer that talks about limits is not one.

def test_cut_off_answer_that_mentions_a_usage_limit_is_not_a_limit(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    talk = "The log shows: Claude usage limit reached. You have hit your usage limit; rate limit exceeded (429)."
    assert ro.LIMIT_PATTERN.search(talk)
    reply_with(monkeypatch, GOOD | {"result": talk, "stop_reason": "max_tokens"})
    row = ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)
    assert "incomplete answer" in row["error"] and row["limit_hit"] is False
    reply_with(monkeypatch, GOOD | {"result": talk}, code=1)
    assert ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)["limit_hit"] is False


# Sent back: the file an answer is first written to had a longer name than the answer, so it could fail at the name limit.

def test_part_file_name_is_no_longer_than_the_answer_name(tmp_path, monkeypatch):
    packet, out = tmp_path / "p.md", tmp_path / "p.answer.md"
    packet.write_text("a packet", encoding="utf-8")
    reply_with(monkeypatch, GOOD)
    real_open, written = Path.open, []

    def watch(self, mode="r", *args, **kwargs):
        if "w" in mode:
            written.append(self.name)
        return real_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watch)
    assert ro.run_one(["claude"], {}, "Do it.", packet, out, 30)["ok"] is True
    monkeypatch.undo()
    assert written and all(len(name) <= len(out.name) for name in written), written
    assert len({ro.part_path(out).name for _ in range(50)}) == 50, "two runs must not share a part file"


@pytest.fixture
def nothing_paid_starts(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(ro, "probe", lambda *a, **k: pytest.fail("a paid probe was started"))
    monkeypatch.setattr(ro.bare, "run_tree", lambda *a, **k: pytest.fail("an agent was started"))


def refused(tmp_path, capsys, *args):
    """Run main on one good packet; give back the exit code and the message of its refusal."""
    (tmp_path / "steps.md").write_text("Summarise.", encoding="utf-8")
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "a.md"),
                 "--budget-usd", "0.1", *args])
    return stopped.value.code, capsys.readouterr().err


# a bare SystemExit also passes on argparse's own "unrecognized arguments", so each guard is named by its message.
@pytest.mark.usefixtures("nothing_paid_starts")
@pytest.mark.parametrize("extra, message", [
    (["--cap-usd", "0.05"], "this batch needs 0.15 dollars, over --cap-usd 0.05"),   # 0.1 for the packet + 0.05 probe
    (["--cap-usd", "nan"], "--cap-usd must be finite and positive"),
    (["--jobs", "0"], "--jobs takes 1 to"),
    (["--packet", "SAME", "--jobs", "1"], "duplicate packet path"),
], ids=["cap-at-the-probe-cost", "cap-nan", "jobs-zero", "same-packet-twice"])
def test_a_bad_cap_or_jobs_or_repeated_packet_is_refused_by_its_own_message(tmp_path, capsys, extra, message):
    extra = [str(tmp_path / "a.md") if x == "SAME" else x for x in extra]
    code, err = refused(tmp_path, capsys, "--model", "haiku", *extra)
    assert code == 2 and message in err, err


# bare.check_model has its own tests; these fail when run_oneshot's main stops asking it.
@pytest.mark.usefixtures("nothing_paid_starts")
@pytest.mark.parametrize("model", ["best", "gpt-5", "opusplan", ""])
def test_an_unlisted_model_is_refused_by_main_before_anything_starts(tmp_path, capsys, model):
    code, err = refused(tmp_path, capsys, "--model", model)
    assert code == 2 and "choose a worker model" in err and f"(got {model!r})" in err, err


@pytest.mark.usefixtures("nothing_paid_starts")
def test_a_run_with_no_model_is_refused_not_given_a_default(tmp_path, capsys):
    code, err = refused(tmp_path, capsys)
    assert code == 2 and "the following arguments are required: --model" in err, err


def said_answer(*texts):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": t} for t in texts]}}


RESULT = {"type": "result", "is_error": False, "result": "last piece", "num_turns": 1, "total_cost_usd": 0.5,
          "usage": {"input_tokens": 10, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 3, "output_tokens": 40}}


@pytest.mark.usefixtures("claude_on_path")
def test_command_has_no_tools_one_turn_and_a_plain_system_prompt():
    cmd = ro.oneshot_cmd("haiku", 0.5, "medium", "Be careful.")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--max-turns") + 1] == "1"
    assert cmd[cmd.index("--system-prompt") + 1] == "Be careful."
    assert "JSON" not in " ".join(cmd)
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd
    assert "--dangerously-skip-permissions" not in cmd


@pytest.mark.usefixtures("claude_on_path")
def test_answer_is_every_piece_joined_not_the_result_field():
    text, result = ro.read_stream(stream(said_answer("first piece, "), said_answer("second piece, "), said_answer("last piece"), RESULT))
    assert text == "first piece, second piece, last piece"
    assert result["num_turns"] == 1


@pytest.mark.usefixtures("claude_on_path")
def test_thinking_blocks_and_junk_lines_are_left_out():
    thinking = {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "A"}]}}
    text, _ = ro.read_stream("not json\n" + stream({"type": "system"}, thinking, RESULT) + "\n[1, 2]\n")
    assert text == "A"


@pytest.mark.usefixtures("claude_on_path")
def test_result_field_is_the_fallback_when_no_piece_was_streamed():
    text, _ = ro.read_stream(stream(RESULT))
    assert text == "last piece"


@pytest.mark.usefixtures("claude_on_path")
def test_no_result_event_gives_none():
    assert ro.read_stream(stream(said_answer("half an answer"))) == ("half an answer", None)


@pytest.mark.usefixtures("claude_on_path")
def test_input_tokens_count_cached_tokens_too():
    assert ro.tokens_in(RESULT) == 213


@pytest.mark.usefixtures("claude_on_path")
def test_same_named_packets_get_different_answer_files(tmp_path):
    a, b, c = tmp_path / "x" / "PACKET.md", tmp_path / "y" / "PACKET.md", tmp_path / "y" / "other.md"
    names = ro.answer_names([a, b, c])
    assert names == {a: "x-PACKET.answer.md", b: "y-PACKET.answer.md", c: "other.answer.md"}


@pytest.mark.usefixtures("claude_on_path")
def test_answer_files_never_collide(tmp_path):
    # p/a.md and p/a.txt, and x/q/P.md and y/q/P.md, each became one answer file and the second overwrote the first.
    packets = [tmp_path / "p" / "a.md", tmp_path / "p" / "a.txt", tmp_path / "x" / "q" / "P.md", tmp_path / "y" / "q" / "P.md"]
    names = ro.answer_names(packets)
    assert len(set(names.values())) == 4, names


@pytest.mark.usefixtures("claude_on_path")
def test_steps_come_before_the_packet():
    assert ro.build_prompt("Do this.\n\n", "# Packet") == "Do this.\n\n# Packet"


@pytest.fixture
def claude_on_path(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude")


def run(tmp_path, *extra):
    (tmp_path / "steps.md").write_text("Summarise.", encoding="utf-8")
    return ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--model", "haiku", "--budget-usd", "0.1", *extra])


@pytest.mark.usefixtures("claude_on_path")
def test_more_than_one_packet_needs_jobs(tmp_path, capsys):
    for n in "ab":
        (tmp_path / f"{n}.md").write_text("p", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        run(tmp_path, "--packets-dir", str(tmp_path), "--glob", "[ab].md")
    assert exc.value.code == 2 and "--jobs is required" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
def test_a_big_run_needs_its_count_confirmed(tmp_path, capsys):
    d = tmp_path / "p"
    d.mkdir()
    for n in range(11):
        (d / f"{n}.md").write_text("p", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(tmp_path, "--packets-dir", str(d), "--jobs", "4")
    assert "--confirm-count 11" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
def test_missing_packet_is_refused_before_anything_starts(tmp_path, capsys):
    with pytest.raises(SystemExit):
        run(tmp_path, "--packet", str(tmp_path / "nope.md"))
    assert "no such packet" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
@pytest.mark.parametrize("extra, want", [((), "1"), (("--pass-env", "DISABLE_PROMPT_CACHING"), "0")])
def test_a_one_turn_worker_writes_no_cache_unless_asked(tmp_path, monkeypatch, extra, want):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setenv("DISABLE_PROMPT_CACHING", "0")   # not passed on unless the user names it
    seen = []

    def fake_run(cmd, input, env, cwd, **kw):
        seen.append(env.get("DISABLE_PROMPT_CACHING"))
        return subprocess.CompletedProcess(cmd, 0, stream(said_answer("done"), RESULT), "")

    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    run(tmp_path, "--packet", str(tmp_path / "a.md"), *extra)
    assert seen and set(seen) == {want}


@pytest.mark.usefixtures("claude_on_path")
def test_answer_and_row_are_written(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    seen = {}

    def fake_run(cmd, input, env, cwd, **kw):
        seen["prompt"], seen["max_out"] = input, env.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS")
        return subprocess.CompletedProcess(cmd, 0, stream(said_answer("part one. "), said_answer("part two."), RESULT), "")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--max-output-tokens", "5000") == 0
    assert seen == {"prompt": "Summarise.\n\nthe packet", "max_out": "5000"}
    out = tmp_path / "answers"
    assert (out / "a.answer.md").read_text(encoding="utf-8") == "part one. part two."
    row = json.loads((out / "results.jsonl").read_text(encoding="utf-8"))
    assert row["ok"] and row["input_tokens"] == 213 and row["output_tokens"] == 40 and row["cost_usd"] == 0.5


@pytest.mark.usefixtures("claude_on_path")
def test_timeout_is_a_failed_row_not_a_crash(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("p", encoding="utf-8")

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", slow)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--timeout", "5") == 10
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert row["error"] == "timed out after 5s" and not row["ok"]


@pytest.mark.usefixtures("claude_on_path")
def test_a_packet_that_cannot_fit_is_not_sent(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("x" * (ro.CANNOT_FIT_BYTES + 10), encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", lambda *a, **k: pytest.fail("a packet that cannot fit was sent"))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 10
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert "cannot fit" in row["error"] and "split" in row["error"]


@pytest.mark.usefixtures("claude_on_path")
def test_a_dense_packet_gets_a_warning_before_the_run(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.md").write_text("x" * (ro.WARN_BYTES + 10), encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(said_answer("ok"), RESULT), ""))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 0
    assert "may be refused as too long" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
def test_too_long_from_the_model_says_to_split(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("p", encoding="utf-8")
    refused = {"type": "result", "is_error": True, "result": "Prompt is too long: the request is ~1125051 tokens (limit 1000000)", "usage": {}}
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stream(refused), ""))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 10
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert row["error"].startswith("too long for one agent") and "split this packet in two" in row["error"]


@pytest.mark.usefixtures("claude_on_path")
def test_default_time_limit_is_fifteen_minutes(tmp_path, monkeypatch):
    # Through main with no --timeout: the constant alone stays 900 when the parser default or the call drifts.
    (tmp_path / "a.md").write_text("p", encoding="utf-8")
    seen = []

    def fake_run(cmd, **kw):
        seen.append(kw["timeout"])
        return subprocess.CompletedProcess(cmd, 0, stream(said_answer("ok"), RESULT), "")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 0
    assert seen == [900]


# --contract: the reader's JSON shape, checked on a one-shot's answer (run_worker.py folded in here).

def good(**over):
    obj = {"status": "complete", "answer": "x", "evidence": [], "proposed_edits": [],
           "missing_context": [], "uncertainties": []}
    return obj | over


@pytest.mark.usefixtures("claude_on_path")
def test_contract_answer_passes_and_cites_a_file_in_the_packet():
    warns = []
    obj = good(evidence=[{"claim": "c", "file": "a.py", "start_line": 1, "end_line": 2}])
    assert ro.check_contract(obj, "### a.py\ncode", warns) == [] and warns == []


@pytest.mark.usefixtures("claude_on_path")
def test_contract_citation_the_packet_does_not_name_is_a_warning_not_a_rejection():
    warns = []
    obj = good(proposed_edits=[{"file": "b.py", "start_line": 1, "end_line": 1, "replacement": "", "rationale": "delete stale line"}])
    assert ro.check_contract(obj, "### a.py", warns) == [] and any("proposed_edits cites b.py" in w for w in warns)


@pytest.mark.usefixtures("claude_on_path")
def test_contract_missing_field_bad_status_and_prose_fail():
    obj = good(status="done")
    del obj["uncertainties"]
    errs = ro.check_contract(obj, "", [])
    assert any("missing field 'uncertainties'" in e for e in errs) and any("status must be one of" in e for e in errs)
    assert ro.parse_answer('Here you go: {"status": "complete"}', []) is None
    assert ro.check_contract(None, "", []) == ["answer is not a single JSON object"]


@pytest.mark.usefixtures("claude_on_path")
def test_contract_fenced_json_is_accepted_with_a_warning():
    warns = []
    assert ro.parse_answer('```json\n{"status": "complete"}\n```', warns) == {"status": "complete"}
    assert "code fence" in warns[0]


@pytest.mark.usefixtures("claude_on_path")
def test_contract_run_puts_the_shape_in_the_prompt_and_fails_a_prose_answer(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    seen = {}

    def fake_run(cmd, input, **kw):
        seen["prompt"], seen["system"] = input, cmd[cmd.index("--system-prompt") + 1]
        return subprocess.CompletedProcess(cmd, 0, stream(said_answer("not json"), RESULT), "")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--contract") == 10
    assert '"status"' in seen["prompt"] and seen["prompt"].endswith("the packet") and "JSON" in seen["system"]
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert not row["ok"] and row["contract"]["errors"] == ["answer is not a single JSON object"]


@pytest.mark.usefixtures("claude_on_path")
def test_contract_run_with_a_good_answer_exits_0(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(said_answer(json.dumps(good())), RESULT), ""))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--contract") == 0


@pytest.mark.usefixtures("claude_on_path")
def test_plan_includes_probe_without_a_launch(tmp_path, monkeypatch, capsys):
    p = tmp_path/"a.md"
    p.write_text("abc")
    monkeypatch.setattr(ro, "probe", lambda *a: pytest.fail("paid probe"))
    assert run(tmp_path, "--packet", str(p), "--plan") == 0
    estimate = json.loads(capsys.readouterr().out)
    # One packet at --budget-usd 0.1 plus the 0.05 probe: the plan must show all of it.
    assert estimate["probe_usd"] == .05 and estimate["ceiling_usd"] == pytest.approx(.15)
    assert not (tmp_path/"answers").exists()


@pytest.mark.usefixtures("claude_on_path")
def test_needs_context_and_probe_cost_visible(tmp_path, monkeypatch, capsys):
    p = tmp_path/"a.md"
    p.write_text("abc")
    monkeypatch.setattr(ro, "probe", lambda *a: {"input_tokens":700,"cost_usd":.02})
    msg = said_answer(json.dumps(good(status="needs_context", answer="")))
    monkeypatch.setattr(ro.bare, "run_tree",lambda cmd,**kw:subprocess.CompletedProcess(cmd,0,stream(msg,RESULT),""))
    assert run(tmp_path,"--packet",str(p),"--contract")==0
    assert json.loads((tmp_path/"answers/results.jsonl").read_bytes())["contract"]["status"]=="needs_context"
    assert json.loads((tmp_path/"answers/probes.jsonl").read_bytes())["cost_usd"]==.02
    assert "0.520000" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
def test_batch_array_rejects_single_object_contract_before_probe(tmp_path, monkeypatch):
    p = tmp_path/"batch.md"
    p.write_text("questions")
    (tmp_path/".prefetch-array").write_text("array")
    monkeypatch.setattr(ro,"probe",lambda *args:pytest.fail("must not probe"))
    assert run(tmp_path, "--packet", str(p), "--plan")==0
    for flags in ([], ["--plan"]):
        with pytest.raises(SystemExit) as stopped:
            run(tmp_path, "--packet", str(p), "--contract",*flags)
        assert stopped.value.code==2


@pytest.mark.usefixtures("claude_on_path")
def test_limit_messages_are_recognised():
    for text in ("Claude usage limit reached", "429 Too Many Requests", "rate_limit_error",
                 "You've hit your Fable limit · resets Dec 2, 3pm (UTC). Switch to another model to continue."):
        assert ro.LIMIT_PATTERN.search(text)
    assert not ro.LIMIT_PATTERN.search("worker timed out")


@pytest.mark.usefixtures("claude_on_path")
def test_worker_model_must_be_chosen():
    for ok in ("haiku", "sonnet", "opus", "fable", "claude-opus-5-5", "claude-haiku-5-5"):
        assert ro.bare.check_model(ok) == ok
    for bad in ("", "gpt-5", "best", "opusplan", "sonnet[1m]"):
        with pytest.raises(ValueError):
            ro.bare.check_model(bad)


@pytest.mark.usefixtures("claude_on_path")
def test_command_is_stripped_and_effort_optional():
    cmd = ro.oneshot_cmd("haiku", None, None, "s")
    for flag in ("--disable-slash-commands", "--strict-mcp-config", "--setting-sources"):
        assert flag in cmd
    assert "--effort" not in cmd and "--max-budget-usd" not in cmd
    assert cmd[cmd.index("--model") + 1] == "haiku"


@pytest.mark.usefixtures("claude_on_path")
@pytest.mark.parametrize("field,value", [("answer", 3), ("evidence", 3), ("evidence", "text"), ("proposed_edits", True),
                                         ("missing_context", {}), ("uncertainties", None)])
def test_contract_wrong_field_type_fails_without_raising(field, value):
    errors = ro.check_contract(good(**{field: value}), "", [])
    assert any(f"field '{field}' must be" in e for e in errors), errors


@pytest.mark.usefixtures("claude_on_path")
def test_claude_not_on_path_is_a_message_and_exit_5(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro.shutil, "which", lambda name: None)
    monkeypatch.setattr(ro.bare, "run_tree", lambda *a, **k: pytest.fail("a process was started"))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 5
    assert "run_oneshot: the claude CLI is not on PATH" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
def test_the_size_limits_agree_with_the_page_and_the_measured_packs():
    """Original public sizing trial: 2 MB packs of notes, 1.1 to 1.27 million tokens, were refused by 12 of 16 Haiku
    readers ("limit 1000000"); a 951,437-token pack went through; re-cut packs of 0.5 to 0.64 million were all read.
    So: the warning comes before notes pass the page's "keep it under" figure, and the refusal before even source
    code, the loosest rate on the page, passes the model's limit. Tokens are counted by the page's own figures."""
    model_limit = 1_000_000
    page = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
    part = page.split("## How much one agent can read")[1].split("\n## ")[0]
    keep = int(re.search(r"Keep it under about ([\d,]+)", part)[1].replace(",", ""))
    code = float(re.search(r"source code runs at about ([\d.]+) bytes a token", part)[1])
    notes = float(re.search(r"logs run at about ([\d.]+)", part)[1])
    warn_mb, refuse_mb = (float(x) for x in re.search(r"warns above ([\d.]+) MB and refuses to send a packet above ([\d.]+) MB", part).groups())
    assert round(warn_mb * 1e6) == ro.WARN_BYTES          # rounded: 2.01 * 1e6 is 2009999.9999999998
    assert round(refuse_mb * 1e6) == ro.CANNOT_FIT_BYTES
    assert 640_000 <= keep < 951_437                      # inside what was read, under what went through
    assert ro.WARN_BYTES / notes <= keep                  # notes are warned about before they pass the figure
    assert ro.CANNOT_FIT_BYTES / code <= model_limit      # nothing over the model's limit is sent, even code
    assert ro.CANNOT_FIT_BYTES / code > keep              # and source code the page calls safe is still sent


# A usage-limit stop comes only from error channels, never from answer text or raw stream bytes.

def _no_result_row(tmp_path, monkeypatch, stdout, stderr=""):
    packet = tmp_path / "a.md"
    packet.write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout, stderr))
    return ro.run_one(["claude"], {}, "Summarise.", packet, tmp_path / "a.answer.md", 60)


@pytest.mark.usefixtures("claude_on_path")
def test_a_429_inside_raw_stream_output_is_not_a_limit(tmp_path, monkeypatch):
    # The agent crashed with no result event and empty stderr; the stdout tail holds token counts and ids.
    # One 429 stands alone (output_tokens) and one is glued to other digits, so a whole-number match is caught too.
    crashed = stream({"type": "system", "subtype": "init", "session_id": "a1b2-4290-c3d4"},
                     {"type": "assistant", "message": {"content": [{"type": "text", "text": "The quota code retries"}],
                                                       "usage": {"output_tokens": 429}}})
    row = _no_result_row(tmp_path, monkeypatch, crashed)
    assert row["error"].startswith("no result") and row["limit_hit"] is False


@pytest.mark.usefixtures("claude_on_path")
def test_a_limit_on_stderr_or_in_an_api_error_event_still_stops(tmp_path, monkeypatch):
    assert _no_result_row(tmp_path, monkeypatch, "", "429 Too Many Requests")["limit_hit"] is True
    api_error = stream({"type": "assistant", "error": "rate_limit",
                        "message": {"content": [{"type": "text", "text": "API Error: Request rejected (429)"}]}})
    assert _no_result_row(tmp_path, monkeypatch, api_error)["limit_hit"] is True


@pytest.mark.usefixtures("claude_on_path")
def test_the_probe_reads_a_limit_from_raw_stdout(monkeypatch):
    raw = '{"type":"system","session_id":"x-1429-y"}\n{"type":"assistant","message":{"usage":{"output_tokens":429}}}'
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, raw, ""))
    check = ro.probe(["claude", "--max-budget-usd", "1"], {}, 30)
    assert "error" in check and check["limit_hit"] is False


# --contract: one valid object wrapped in prose is flagged as recoverable, never accepted silently.

PROSE_WRAPPED = "Here is the JSON:\n" + json.dumps(good()) + "\n\nLet me know if you need more."


def _contract_run(tmp_path, monkeypatch, answer, *extra):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(said_answer(answer), RESULT), ""))
    code = run(tmp_path, "--packet", str(tmp_path / "a.md"), "--contract", *extra)
    return code, json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))


@pytest.mark.usefixtures("claude_on_path")
def test_a_valid_object_in_prose_is_not_flagged_recoverable(tmp_path, monkeypatch):
    code, row = _contract_run(tmp_path, monkeypatch, PROSE_WRAPPED)
    assert code == 10 and not row["ok"] and not row["contract"]["ok"]
    assert row["contract"]["errors"] == ["answer is not a single JSON object"]
    assert row["contract"].get("recoverable") is True
    assert any("valid contract object found at offset 18" in w for w in row["contract"]["warnings"])
    saved = tmp_path / "answers" / "a.recovered.json"
    assert row["contract"]["recovered_file"] == str(saved)
    assert json.loads(saved.read_text(encoding="utf-8")) == good()


@pytest.mark.usefixtures("claude_on_path")
def test_accept_embedded_json_turns_a_recoverable_row_ok_with_a_warning(tmp_path, monkeypatch):
    code, row = _contract_run(tmp_path, monkeypatch, PROSE_WRAPPED, "--accept-embedded-json")
    assert code == 0 and row["ok"] and row["contract"]["ok"] and row["contract"]["recovered"] is True
    assert row["contract"]["status"] == "complete" and row["contract"]["errors"] == []
    assert any("--accept-embedded-json" in w for w in row["contract"]["warnings"])


@pytest.mark.usefixtures("claude_on_path")
@pytest.mark.parametrize("answer", [
    "First " + json.dumps(good()) + " and second " + json.dumps(good()),   # two objects: none
    "Here: " + json.dumps(good(status="done")),                           # one object that fails the contract
    "Here: " + json.dumps(good())[:-1] + ', "status": "complete"}',        # duplicate key its only defect, still strict
    "no JSON at all",
])
def test_nothing_is_recoverable_unless_exactly_one_object_passes(tmp_path, monkeypatch, answer):
    code, row = _contract_run(tmp_path, monkeypatch, answer, "--accept-embedded-json")
    assert code == 10 and not row["ok"] and "recoverable" not in row["contract"]
    assert not (tmp_path / "answers" / "a.recovered.json").exists()


@pytest.mark.usefixtures("claude_on_path")
def test_accept_embedded_json_needs_contract(tmp_path, capsys):
    (tmp_path / "a.md").write_text("p", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(tmp_path, "--packet", str(tmp_path / "a.md"), "--accept-embedded-json")
    assert "--accept-embedded-json needs --contract" in capsys.readouterr().err


@pytest.mark.usefixtures("claude_on_path")
def test_a_json_syntax_error_is_named_in_the_warnings():
    warns = []
    assert ro.parse_answer('{"status": "complete",}', warns) is None
    assert any(w.startswith("answer rejected: not valid JSON") for w in warns), warns


@pytest.mark.usefixtures("claude_on_path")
@pytest.mark.parametrize("text, form", [
    ('{"a": 1}', "whole"),
    ('```json\n{"a": 1}\n```', "fence"),
    ('Done.\n```json\n{"a": {"b": [1, 2]}}\n```\nThanks', "embedded"),
    ('Template {DIR} then {"a": 1} end', "embedded"),
    ('{"a": 1} and {"b": 2}', None),
    ('[{"a": 1}]', None),
    ('Results: [{"a": 1}]', None),
    ("no object here", None),
    ("", None),
])
def test_find_answer_object(text, form):
    found, obj, _start, _end = ro.bare.find_answer_object(text)
    assert found == form
    assert (obj is None) == (form is None)


# After a usage limit, every packet that never started gets its own row, so the rerun list is one filter.

@pytest.mark.usefixtures("claude_on_path")
def test_packets_skipped_after_a_limit_leave_no_row(tmp_path, monkeypatch, capsys):
    d = tmp_path / "p"
    d.mkdir()
    for n in "abcd":
        (d / f"{n}.md").write_text(f"packet {n}", encoding="utf-8")
    sent = []

    def limited(cmd, input, **kw):
        sent.append(input)
        return subprocess.CompletedProcess(cmd, 1, "", "429 Too Many Requests")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", limited)
    assert run(tmp_path, "--packets-dir", str(d), "--jobs", "1") == 11
    assert len(sent) == 1, "packets were sent after the limit"
    rows = [json.loads(line) for line in (d / "answers" / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sorted(Path(r["packet"]).name for r in rows) == ["a.md", "b.md", "c.md", "d.md"], rows
    skipped = [r for r in rows if r.get("error") == "not started: usage limit"]
    assert [Path(r["packet"]).name for r in skipped] == ["b.md", "c.md", "d.md"]
    assert all(not r["ok"] and r["cost_usd"] == 0 and r["cost_known"] is True for r in skipped)
    err = capsys.readouterr().err
    assert "3 packet(s) not started after the usage limit" in err and "b.md" in err


# The event Claude Code writes when a safeguards stop makes it retry on another model (seen 26 Dec 2026).
SWAP = {"type": "system", "subtype": "model_refusal_fallback", "trigger": "refusal", "direction": "retry", "scope": "session",
        "original_model": "claude-opus-5-6", "fallback_model": "claude-opus-4-8", "api_refusal_category": "cyber"}


def _oneshot_row(tmp_path, monkeypatch, events):
    packet = tmp_path / "p.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    out = tmp_path / "p.answer.md"
    proc = types.SimpleNamespace(stdout="\n".join(json.dumps(e) for e in events), stderr="", returncode=0)
    monkeypatch.setattr(ro.bare, "run_tree", lambda *args, **kwargs: proc)
    monkeypatch.setattr(ro, "tokens_in", lambda result: 10)
    return ro.run_one(["claude"], {}, "Do the task.", packet, out, 30), out


def _said(model, text="the answer"):
    return {"type": "assistant", "message": {"model": model, "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}}


RESULT_OK = {"type": "result", "subtype": "success", "is_error": False, "result": "the answer", "num_turns": 1,
             "total_cost_usd": 0.5, "stop_reason": "end_turn", "usage": {"input_tokens": 10, "output_tokens": 4}}


def test_a_run_answered_by_a_swapped_model_is_not_ok(tmp_path, monkeypatch):
    row, out = _oneshot_row(tmp_path, monkeypatch, [_said("claude-opus-5-6", ""), SWAP, _said("claude-opus-4-8"), RESULT_OK])
    assert row["ok"] is False
    assert row["model_swap"] == [{"from": "claude-opus-5-6", "to": "claude-opus-4-8", "why": "cyber"}]
    for word in ("claude-opus-5-6", "claude-opus-4-8", "cyber", "not counted as done"):
        assert word in row["error"], word
    assert out.read_text(encoding="utf-8") == "the answer"   # kept for a look, as an incomplete answer is


def test_two_answering_models_with_no_swap_event_are_still_caught(tmp_path, monkeypatch):
    row, _ = _oneshot_row(tmp_path, monkeypatch, [_said("claude-sonnet-5-6", ""), _said("claude-sonnet-5"), RESULT_OK])
    assert row["ok"] is False
    assert row["model_swap"] == [{"from": "claude-sonnet-5-6", "to": "claude-sonnet-5", "why": "not recorded"}]


def test_a_run_on_one_model_is_ok_and_carries_no_swap(tmp_path, monkeypatch):
    row, _ = _oneshot_row(tmp_path, monkeypatch, [_said("claude-opus-5-6"), RESULT_OK])
    assert row["ok"] is True and "model_swap" not in row and "error" not in row


# Prefetch's questions.py check and packet.py --missing-from read these four fields. No launcher wrote them before 2.8.13,
# so both fell back to matching an answer by its name, and an answer edited after its run passed.
@pytest.mark.usefixtures("claude_on_path")
def test_each_receipt_says_which_input_prompt_and_answer_it_is_about(tmp_path, monkeypatch):
    packets = tmp_path / "in"
    packets.mkdir()
    (packets / "a.md").write_bytes("\ufeffthe packet\r\nline two\r\n".encode("utf-8"))   # a byte order mark and CRLF, as Windows saves
    (packets / "b.md").write_text("this one times out", encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})

    def agent(cmd, **kw):
        if "times out" in kw["input"]:
            raise subprocess.TimeoutExpired(cmd, kw["timeout"])
        return subprocess.CompletedProcess(cmd, 0, stream(said_answer("the answer\nline two"), RESULT), "")
    monkeypatch.setattr(ro.bare, "run_tree", agent)
    out = tmp_path / "out"
    assert run(tmp_path, "--packets-dir", str(packets), "--out-dir", str(out), "--jobs", "1") == 10
    rows = {Path(r["packet"]).name: r for r in map(json.loads, (out / "results.jsonl").read_text(encoding="utf-8").splitlines())}
    sent = rows["a.md"]
    assert sent["ok"] is True and Path(sent["packet_path"]).is_absolute()
    assert Path(sent["packet_path"]) == (packets / "a.md").resolve() and sent["answer_name"] == "a.answer.md"
    # The prompt as Prefetch rebuilds it: the steps with trailing space off, two line feeds, the packet as read.
    assert sent["prompt_sha256"] == hashlib.sha256("Summarise.\n\nthe packet\nline two\n".encode("utf-8")).hexdigest()
    answer = (out / "a.answer.md").read_bytes()
    assert (sent["answer_sha256"], sent["answer_bytes"]) == (hashlib.sha256(answer).hexdigest(), len(answer))
    failed = rows["b.md"]                           # a row with no answer still says which input and prompt it was about
    assert failed["ok"] is False and Path(failed["packet_path"]) == (packets / "b.md").resolve()
    assert failed["answer_name"] == "b.answer.md" and "answer_sha256" not in failed
    assert failed["prompt_sha256"] == hashlib.sha256(b"Summarise.\n\nthis one times out").hexdigest()


# One unit was planned as four agents: the prompt file, the brief and the wider packet sat beside the packet.
@pytest.mark.usefixtures("claude_on_path")
def test_plan_names_every_packet_and_warns_about_files_that_are_not_packets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ro, "probe", lambda *a: pytest.fail("paid probe"))
    for name in ("brief.md", "unit-a.md", "unit-a.wide.md", "lonely.wide.md"):
        (tmp_path / name).write_text("text", encoding="utf-8")
    assert ro.packet_warnings(None, [tmp_path / "x" / "a.wide.md", tmp_path / "y" / "a.md"]) == []   # another folder's a.md is not its narrow packet
    assert run(tmp_path, "--packets-dir", str(tmp_path), "--jobs", "2", "--plan") == 0
    plan = json.loads(capsys.readouterr().out)
    # Nothing is left out: the warning is advice, and the count and the ceiling still cover every file.
    assert plan["packets"] == 5 and plan["packet_names"] == ["brief.md", "lonely.wide.md", "steps.md", "unit-a.md", "unit-a.wide.md"]
    assert plan["ceiling_usd"] == pytest.approx(0.55)
    warned = {w.split()[0] for w in plan["warnings"]}
    assert warned == {"brief.md", "steps.md", "unit-a.wide.md"}, plan["warnings"]   # a wide packet with no narrow one beside it is a packet
    assert any("prompt file" in w for w in plan["warnings"])

    tidy = tmp_path / "packets"
    tidy.mkdir()
    (tidy / "unit-a.md").write_text("text", encoding="utf-8")
    assert run(tmp_path, "--packets-dir", str(tidy), "--plan") == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["packet_names"] == ["unit-a.md"] and plan["warnings"] == []


@pytest.mark.usefixtures("claude_on_path")
def test_a_launch_says_the_same_warnings_and_still_sends_every_packet(tmp_path, monkeypatch, capsys):
    (tmp_path / "unit-a.md").write_text("text", encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    sent = []
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: sent.append(kw["input"]) or subprocess.CompletedProcess(
        cmd, 0, stream(said_answer("ok"), RESULT), ""))
    assert run(tmp_path, "--packets-dir", str(tmp_path), "--jobs", "1") == 0
    assert len(sent) == 2 and "WARNING steps.md is the prompt file" in capsys.readouterr().err


# 13 readers answered `complete`; two were wrong because their packets left out the test file, and said so in
# missing_context. The summary showed only the status counts, so nothing surfaced it.
@pytest.mark.usefixtures("claude_on_path")
def test_summary_counts_complete_answers_that_list_missing_context(tmp_path, monkeypatch, capsys):
    for name in ("gap.md", "whole.md"):
        (tmp_path / "in").mkdir(exist_ok=True)
        (tmp_path / "in" / name).write_text(name, encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    lacks = [{"symbol_or_range": "tests/test_x.py", "reason": "not in the packet"}]

    def agent(cmd, **kw):
        reply = good(missing_context=lacks if "gap.md" in kw["input"] else [])
        return subprocess.CompletedProcess(cmd, 0, stream(said_answer(json.dumps(reply)), RESULT), "")
    monkeypatch.setattr(ro.bare, "run_tree", agent)
    assert run(tmp_path, "--packets-dir", str(tmp_path / "in"), "--out-dir", str(tmp_path / "out"), "--jobs", "1", "--contract") == 0
    rows = {Path(r["packet"]).name: r for r in map(json.loads, (tmp_path / "out" / "results.jsonl").read_text(encoding="utf-8").splitlines())}
    assert (rows["gap.md"]["contract"]["missing_context"], rows["whole.md"]["contract"]["missing_context"]) == (1, 0)
    said = capsys.readouterr().err
    assert "1 complete answer(s) also list missing_context (gap.md)" in said


# A rerun into the same --out-dir deleted the earlier answer before it started. When the new attempt then failed,
# the only copy of a paid answer was gone.
def test_a_failed_rerun_keeps_the_earlier_answer_and_a_good_one_replaces_it(tmp_path, monkeypatch):
    argv, out, packets = batch(tmp_path, monkeypatch)
    assert ro.main(argv) == 0
    answer = out / "p0.answer.md"
    first = answer.read_bytes()
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, kw["timeout"])))
    assert ro.main(argv) == 10
    row = rows_of(out)[-1]
    assert row["ok"] is False and not answer.exists()                      # a failed attempt never passes for an answer
    kept = Path(row["earlier_answer"])
    assert kept.parent == out and ro.PART.fullmatch(kept.name) and kept.read_bytes() == first

    reply_with(monkeypatch, GOOD)
    assert ro.main(argv) == 0
    assert rows_of(out)[-1]["ok"] is True and "earlier_answer" not in rows_of(out)[-1] and answer.is_file()
    assert [p.name for p in out.iterdir() if ro.PART.fullmatch(p.name)] == [kept.name]   # the good run set nothing new aside
