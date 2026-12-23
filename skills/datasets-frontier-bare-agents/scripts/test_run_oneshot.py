"""Offline tests for run_oneshot.py: the command line, joining a streamed answer, naming and refusals.
No agent is started; run with: python -m pytest -q test_run_oneshot.py
"""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def said(*texts):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": t} for t in texts]}}


RESULT = {"type": "result", "is_error": False, "result": "last piece", "num_turns": 1, "total_cost_usd": 0.5,
          "usage": {"input_tokens": 10, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 3, "output_tokens": 40}}


def test_command_has_no_tools_one_turn_and_a_plain_system_prompt():
    cmd = ro.oneshot_cmd("haiku", 0.5, "medium", "Be careful.")
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--max-turns") + 1] == "1"
    assert cmd[cmd.index("--system-prompt") + 1] == "Be careful."
    assert "JSON" not in " ".join(cmd)
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd
    assert "--dangerously-skip-permissions" not in cmd


def test_answer_is_every_piece_joined_not_the_result_field():
    text, result = ro.read_stream(stream(said("first piece, "), said("second piece, "), said("last piece"), RESULT))
    assert text == "first piece, second piece, last piece"
    assert result["num_turns"] == 1


def test_thinking_blocks_and_junk_lines_are_left_out():
    thinking = {"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "A"}]}}
    text, _ = ro.read_stream("not json\n" + stream({"type": "system"}, thinking, RESULT) + "\n[1, 2]\n")
    assert text == "A"


def test_result_field_is_the_fallback_when_no_piece_was_streamed():
    text, _ = ro.read_stream(stream(RESULT))
    assert text == "last piece"


def test_no_result_event_gives_none():
    assert ro.read_stream(stream(said("half an answer"))) == ("half an answer", None)


def test_input_tokens_count_cached_tokens_too():
    assert ro.tokens_in(RESULT) == 213


def test_same_named_packets_get_different_answer_files(tmp_path):
    a, b, c = tmp_path / "x" / "PACKET.md", tmp_path / "y" / "PACKET.md", tmp_path / "y" / "other.md"
    names = ro.answer_names([a, b, c])
    assert names == {a: "x-PACKET.answer.md", b: "y-PACKET.answer.md", c: "other.answer.md"}


def test_answer_files_never_collide(tmp_path):
    # p/a.md and p/a.txt, and x/q/P.md and y/q/P.md, each became one answer file and the second overwrote the first.
    packets = [tmp_path / "p" / "a.md", tmp_path / "p" / "a.txt", tmp_path / "x" / "q" / "P.md", tmp_path / "y" / "q" / "P.md"]
    names = ro.answer_names(packets)
    assert len(set(names.values())) == 4, names


def test_steps_come_before_the_packet():
    assert ro.build_prompt("Do this.\n\n", "# Packet") == "Do this.\n\n# Packet"


@pytest.fixture(autouse=True)
def claude_on_path(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/claude")


def run(tmp_path, *extra):
    (tmp_path / "steps.md").write_text("Summarise.", encoding="utf-8")
    return ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--model", "haiku", "--budget-usd", "0.1", *extra])


def test_more_than_one_packet_needs_jobs(tmp_path, capsys):
    for n in "ab":
        (tmp_path / f"{n}.md").write_text("p", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        run(tmp_path, "--packets-dir", str(tmp_path), "--glob", "[ab].md")
    assert exc.value.code == 2 and "--jobs is required" in capsys.readouterr().err


def test_a_big_run_needs_its_count_confirmed(tmp_path, capsys):
    d = tmp_path / "p"
    d.mkdir()
    for n in range(11):
        (d / f"{n}.md").write_text("p", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(tmp_path, "--packets-dir", str(d), "--jobs", "4")
    assert "--confirm-count 11" in capsys.readouterr().err


def test_missing_packet_is_refused_before_anything_starts(tmp_path, capsys):
    with pytest.raises(SystemExit):
        run(tmp_path, "--packet", str(tmp_path / "nope.md"))
    assert "no such packet" in capsys.readouterr().err


@pytest.mark.parametrize("extra, want", [((), "1"), (("--pass-env", "DISABLE_PROMPT_CACHING"), "0")])
def test_a_one_turn_worker_writes_no_cache_unless_asked(tmp_path, monkeypatch, extra, want):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setenv("DISABLE_PROMPT_CACHING", "0")   # not passed on unless the user names it
    seen = []

    def fake_run(cmd, input, env, cwd, **kw):
        seen.append(env.get("DISABLE_PROMPT_CACHING"))
        return subprocess.CompletedProcess(cmd, 0, stream(said("done"), RESULT), "")

    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    run(tmp_path, "--packet", str(tmp_path / "a.md"), *extra)
    assert seen and set(seen) == {want}


def test_answer_and_row_are_written(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    seen = {}

    def fake_run(cmd, input, env, cwd, **kw):
        seen["prompt"], seen["max_out"] = input, env.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS")
        return subprocess.CompletedProcess(cmd, 0, stream(said("part one. "), said("part two."), RESULT), "")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--max-output-tokens", "5000") == 0
    assert seen == {"prompt": "Summarise.\n\nthe packet", "max_out": "5000"}
    out = tmp_path / "answers"
    assert (out / "a.answer.md").read_text(encoding="utf-8") == "part one. part two."
    row = json.loads((out / "results.jsonl").read_text(encoding="utf-8"))
    assert row["ok"] and row["input_tokens"] == 213 and row["output_tokens"] == 40 and row["cost_usd"] == 0.5


def test_timeout_is_a_failed_row_not_a_crash(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("p", encoding="utf-8")

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw["timeout"])
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", slow)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--timeout", "5") == 10
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert row["error"] == "timed out after 5s" and not row["ok"]


def test_a_packet_that_cannot_fit_is_not_sent(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("x" * (ro.CANNOT_FIT_BYTES + 10), encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", lambda *a, **k: pytest.fail("a packet that cannot fit was sent"))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 10
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert "cannot fit" in row["error"] and "split" in row["error"]


def test_a_dense_packet_gets_a_warning_before_the_run(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.md").write_text("x" * (ro.WARN_BYTES + 10), encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(said("ok"), RESULT), ""))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 0
    assert "may be refused as too long" in capsys.readouterr().err


def test_too_long_from_the_model_says_to_split(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("p", encoding="utf-8")
    refused = {"type": "result", "is_error": True, "result": "Prompt is too long: the request is ~1125051 tokens (limit 1000000)", "usage": {}}
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stream(refused), ""))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 10
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert row["error"].startswith("too long for one agent") and "split this packet in two" in row["error"]


def test_default_time_limit_is_fifteen_minutes(tmp_path, monkeypatch):
    # Through main with no --timeout: the constant alone stays 900 when the parser default or the call drifts.
    (tmp_path / "a.md").write_text("p", encoding="utf-8")
    seen = []

    def fake_run(cmd, **kw):
        seen.append(kw["timeout"])
        return subprocess.CompletedProcess(cmd, 0, stream(said("ok"), RESULT), "")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 0
    assert seen == [900]


# --contract: the reader's JSON shape, checked on a one-shot's answer (run_worker.py folded in here).

def good(**over):
    obj = {"status": "complete", "answer": "x", "evidence": [], "proposed_edits": [],
           "missing_context": [], "uncertainties": []}
    return obj | over


def test_contract_answer_passes_and_cites_a_file_in_the_packet():
    warns = []
    obj = good(evidence=[{"claim": "c", "file": "a.py", "start_line": 1, "end_line": 2}])
    assert ro.check_contract(obj, "### a.py\ncode", warns) == [] and warns == []


def test_contract_citation_the_packet_does_not_name_is_a_warning_not_a_rejection():
    warns = []
    obj = good(proposed_edits=[{"file": "b.py", "start_line": 1, "end_line": 1, "replacement": "", "rationale": "delete stale line"}])
    assert ro.check_contract(obj, "### a.py", warns) == [] and any("proposed_edits cites b.py" in w for w in warns)


def test_contract_missing_field_bad_status_and_prose_fail():
    obj = good(status="done")
    del obj["uncertainties"]
    errs = ro.check_contract(obj, "", [])
    assert any("missing field 'uncertainties'" in e for e in errs) and any("status must be one of" in e for e in errs)
    assert ro.parse_answer('Here you go: {"status": "complete"}', []) is None
    assert ro.check_contract(None, "", []) == ["answer is not a single JSON object"]


def test_contract_fenced_json_is_accepted_with_a_warning():
    warns = []
    assert ro.parse_answer('```json\n{"status": "complete"}\n```', warns) == {"status": "complete"}
    assert "code fence" in warns[0]


def test_contract_run_puts_the_shape_in_the_prompt_and_fails_a_prose_answer(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    seen = {}

    def fake_run(cmd, input, **kw):
        seen["prompt"], seen["system"] = input, cmd[cmd.index("--system-prompt") + 1]
        return subprocess.CompletedProcess(cmd, 0, stream(said("not json"), RESULT), "")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree", fake_run)
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--contract") == 10
    assert '"status"' in seen["prompt"] and seen["prompt"].endswith("the packet") and "JSON" in seen["system"]
    row = json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))
    assert not row["ok"] and row["contract"]["errors"] == ["answer is not a single JSON object"]


def test_contract_run_with_a_good_answer_exits_0(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(said(json.dumps(good())), RESULT), ""))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md"), "--contract") == 0


def test_plan_includes_probe_without_a_launch(tmp_path, monkeypatch, capsys):
    p = tmp_path/"a.md"
    p.write_text("abc")
    monkeypatch.setattr(ro, "probe", lambda *a: pytest.fail("paid probe"))
    assert run(tmp_path, "--packet", str(p), "--plan") == 0
    estimate = json.loads(capsys.readouterr().out)
    # One packet at --budget-usd 0.1 plus the 0.05 probe: the plan must show all of it.
    assert estimate["probe_usd"] == .05 and estimate["ceiling_usd"] == pytest.approx(.15)
    assert not (tmp_path/"answers").exists()


def test_needs_context_and_probe_cost_visible(tmp_path, monkeypatch, capsys):
    p = tmp_path/"a.md"
    p.write_text("abc")
    monkeypatch.setattr(ro, "probe", lambda *a: {"input_tokens":700,"cost_usd":.02})
    msg = said(json.dumps(good(status="needs_context", answer="")))
    monkeypatch.setattr(ro.bare, "run_tree",lambda cmd,**kw:subprocess.CompletedProcess(cmd,0,stream(msg,RESULT),""))
    assert run(tmp_path,"--packet",str(p),"--contract")==0
    assert json.loads((tmp_path/"answers/results.jsonl").read_bytes())["contract"]["status"]=="needs_context"
    assert json.loads((tmp_path/"answers/probes.jsonl").read_bytes())["cost_usd"]==.02
    assert "0.520000" in capsys.readouterr().err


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


def test_limit_messages_are_recognised():
    for text in ("Claude usage limit reached", "429 Too Many Requests", "rate_limit_error",
                 "You've hit your Fable limit · resets Dec 2, 3pm (UTC). Switch to another model to continue."):
        assert ro.LIMIT_PATTERN.search(text)
    assert not ro.LIMIT_PATTERN.search("worker timed out")


def test_worker_model_must_be_chosen():
    for ok in ("haiku", "sonnet", "opus", "fable", "claude-opus-5-5", "claude-haiku-5-5"):
        assert ro.bare.check_model(ok) == ok
    for bad in ("", "gpt-5", "best", "opusplan", "sonnet[1m]"):
        with pytest.raises(ValueError):
            ro.bare.check_model(bad)


def test_command_is_stripped_and_effort_optional():
    cmd = ro.oneshot_cmd("haiku", None, None, "s")
    for flag in ("--disable-slash-commands", "--strict-mcp-config", "--setting-sources"):
        assert flag in cmd
    assert "--effort" not in cmd and "--max-budget-usd" not in cmd
    assert cmd[cmd.index("--model") + 1] == "haiku"


@pytest.mark.parametrize("field,value", [("answer", 3), ("evidence", 3), ("evidence", "text"), ("proposed_edits", True),
                                         ("missing_context", {}), ("uncertainties", None)])
def test_contract_wrong_field_type_fails_without_raising(field, value):
    errors = ro.check_contract(good(**{field: value}), "", [])
    assert any(f"field '{field}' must be" in e for e in errors), errors


def test_claude_not_on_path_is_a_message_and_exit_5(tmp_path, monkeypatch, capsys):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro.shutil, "which", lambda name: None)
    monkeypatch.setattr(ro.bare, "run_tree", lambda *a, **k: pytest.fail("a process was started"))
    assert run(tmp_path, "--packet", str(tmp_path / "a.md")) == 5
    assert "run_oneshot: the claude CLI is not on PATH" in capsys.readouterr().err


def test_the_size_limits_agree_with_the_page_and_the_measured_packs():
    """Original public sizing trial: 2 MB packs of notes, 1.1 to 1.27 million tokens, were refused by 12 of 16 Haiku
    readers ("limit 1000000"); a 951,437-token pack went through; re-cut packs of 0.5 to 0.64 million were all read.
    So: the warning comes before notes pass the page's "keep it under" figure, and the refusal before even source
    code, the loosest rate on the page, passes the model's limit. Tokens are counted by the page's own figures."""
    model_limit = 1_000_000
    page = (Path(__file__).resolve().parent.parent / "SKILL.md").read_text(encoding="utf-8")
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


# A usage-limit stop comes only from error channels, never from answer text or raw stream bytes (B3-6).

def _no_result_row(tmp_path, monkeypatch, stdout, stderr=""):
    packet = tmp_path / "a.md"
    packet.write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout, stderr))
    return ro.run_one(["claude"], {}, "Summarise.", packet, tmp_path / "a.answer.md", 60)


def test_reveals_bug_a_429_inside_raw_stream_output_is_not_a_limit(tmp_path, monkeypatch):
    # The agent crashed with no result event and empty stderr; the stdout tail holds token counts and ids.
    # One 429 stands alone (output_tokens) and one is glued to other digits, so a whole-number match is caught too.
    crashed = stream({"type": "system", "subtype": "init", "session_id": "a1b2-4290-c3d4"},
                     {"type": "assistant", "message": {"content": [{"type": "text", "text": "The quota code retries"}],
                                                       "usage": {"output_tokens": 429}}})
    row = _no_result_row(tmp_path, monkeypatch, crashed)
    assert row["error"].startswith("no result") and row["limit_hit"] is False


def test_a_limit_on_stderr_or_in_an_api_error_event_still_stops(tmp_path, monkeypatch):
    assert _no_result_row(tmp_path, monkeypatch, "", "429 Too Many Requests")["limit_hit"] is True
    api_error = stream({"type": "assistant", "error": "rate_limit",
                        "message": {"content": [{"type": "text", "text": "API Error: Request rejected (429)"}]}})
    assert _no_result_row(tmp_path, monkeypatch, api_error)["limit_hit"] is True


def test_reveals_bug_the_probe_reads_a_limit_from_raw_stdout(monkeypatch):
    raw = '{"type":"system","session_id":"x-1429-y"}\n{"type":"assistant","message":{"usage":{"output_tokens":429}}}'
    monkeypatch.setattr(ro.bare, "run_tree", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, raw, ""))
    check = ro.probe(["claude", "--max-budget-usd", "1"], {}, 30)
    assert "error" in check and check["limit_hit"] is False


# --contract: one valid object wrapped in prose is flagged as recoverable, never accepted silently (B3-1).

PROSE_WRAPPED = "Here is the JSON:\n" + json.dumps(good()) + "\n\nLet me know if you need more."


def _contract_run(tmp_path, monkeypatch, answer, *extra):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"input_tokens": 700})
    monkeypatch.setattr(ro.bare, "run_tree",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stream(said(answer), RESULT), ""))
    code = run(tmp_path, "--packet", str(tmp_path / "a.md"), "--contract", *extra)
    return code, json.loads((tmp_path / "answers" / "results.jsonl").read_text(encoding="utf-8"))


def test_reveals_bug_a_valid_object_in_prose_is_not_flagged_recoverable(tmp_path, monkeypatch):
    code, row = _contract_run(tmp_path, monkeypatch, PROSE_WRAPPED)
    assert code == 10 and not row["ok"] and not row["contract"]["ok"]
    assert row["contract"]["errors"] == ["answer is not a single JSON object"]
    assert row["contract"].get("recoverable") is True
    assert any("valid contract object found at offset 18" in w for w in row["contract"]["warnings"])
    saved = tmp_path / "answers" / "a.recovered.json"
    assert row["contract"]["recovered_file"] == str(saved)
    assert json.loads(saved.read_text(encoding="utf-8")) == good()


def test_accept_embedded_json_turns_a_recoverable_row_ok_with_a_warning(tmp_path, monkeypatch):
    code, row = _contract_run(tmp_path, monkeypatch, PROSE_WRAPPED, "--accept-embedded-json")
    assert code == 0 and row["ok"] and row["contract"]["ok"] and row["contract"]["recovered"] is True
    assert row["contract"]["status"] == "complete" and row["contract"]["errors"] == []
    assert any("--accept-embedded-json" in w for w in row["contract"]["warnings"])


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


def test_accept_embedded_json_needs_contract(tmp_path, capsys):
    (tmp_path / "a.md").write_text("p", encoding="utf-8")
    with pytest.raises(SystemExit):
        run(tmp_path, "--packet", str(tmp_path / "a.md"), "--accept-embedded-json")
    assert "--accept-embedded-json needs --contract" in capsys.readouterr().err


def test_a_json_syntax_error_is_named_in_the_warnings():
    warns = []
    assert ro.parse_answer('{"status": "complete",}', warns) is None
    assert any(w.startswith("answer rejected: not valid JSON") for w in warns), warns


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


# After a usage limit, every packet that never started gets its own row, so the rerun list is one filter (B3-4).

def test_reveals_bug_packets_skipped_after_a_limit_leave_no_row(tmp_path, monkeypatch, capsys):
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
