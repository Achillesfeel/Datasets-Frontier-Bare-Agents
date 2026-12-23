"""Review slice 18 of run_oneshot.py: each test reveals one checked fault (C180 to C197). Behavioural, offline,
and no claude is started: bare.run_tree and the probe are replaced."""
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

USAGE = {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 1}
GOOD = {"type": "result", "is_error": False, "result": "the answer", "num_turns": 1, "total_cost_usd": 0.1, "usage": USAGE}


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


# C180: a .cmd shim is run through cmd.exe, which cuts the command line at a newline and reads " % & | itself.

@pytest.mark.parametrize("system", ["line one\nline two", "line one\r\nline two", 'say "hi" & calc', "show %USERPROFILE%",
                                    "a&b", "a|b", "a>b", "a<b", "a^b"])
def test_c180_cmd_shim_refuses_a_system_prompt_cmd_exe_would_reparse(monkeypatch, system):
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\Users\me\AppData\Roaming\npm\claude.CMD")
    with pytest.raises(ValueError, match="system prompt"):
        ro.oneshot_cmd("haiku", 0.5, None, system)


def test_c180_own_prompts_pass_through_a_shim_and_an_exe_takes_any_prompt(monkeypatch):
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\npm\claude.cmd")
    for system in (ro.DEFAULT_SYSTEM, ro.CONTRACT_SYSTEM):
        cmd = ro.oneshot_cmd("haiku", 0.5, None, system)
        assert cmd[0] == r"C:\npm\claude.cmd" and cmd[cmd.index("--system-prompt") + 1] == system
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\bin\claude.exe")
    cmd = ro.oneshot_cmd("haiku", 0.5, None, 'two\nlines, "quoted" & 100%')   # CreateProcess quoting holds for an .exe
    assert cmd[cmd.index("--system-prompt") + 1] == 'two\nlines, "quoted" & 100%'


# C183: already dealt with in packet_inputs; kept as a guard.

@pytest.mark.parametrize("glob", [
    "", "/data/*.md",
    pytest.param("C:\\packets\\*.md", marks=pytest.mark.skipif(os.name != "nt", reason="elsewhere this is a relative pattern that matches nothing"))])
def test_c183_bad_glob_is_a_usage_error(tmp_path, monkeypatch, capsys, glob):
    argv, _, packets = batch(tmp_path, monkeypatch)
    argv = argv[:argv.index("--packet")] + ["--packets-dir", str(packets[0].parent), "--glob", glob]
    with pytest.raises(SystemExit) as stopped:
        ro.main(argv)
    assert stopped.value.code == 2 and "bad --glob" in capsys.readouterr().err


# C184: the probe's budget was set to the probe figure even when the caller allowed one agent less.

@pytest.mark.parametrize("given,most", [("0.001", 0.001), ("1", ro.bare.ONESHOT_PROBE_USD), ("0.05", 0.05)])
def test_c184_probe_never_gets_more_than_the_agent_budget(monkeypatch, given, most):
    seen = []
    monkeypatch.setattr(ro.bare, "probe", lambda pcmd, **kw: seen.append(pcmd) or {"input_tokens": 5, "cost_usd": 0.0})
    ro.probe(["claude", "--max-budget-usd", given, "--model", "haiku"], {}, 30)
    sent = seen[0][seen[0].index("--max-budget-usd") + 1]
    assert float(sent) == most, f"the probe may spend ${sent}, the agent ${given}"


# C185: a packet too large for any agent was read whole (twice) before its size was looked at.

def test_c185_oversized_packet_is_refused_by_its_size_without_being_read(tmp_path, monkeypatch):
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


def test_c185_packet_at_the_limit_is_still_sent(tmp_path, monkeypatch):
    packet, out = tmp_path / "p.md", tmp_path / "p.answer.md"
    packet.write_bytes(b"x" * 80)
    monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 100)
    reply_with(monkeypatch, GOOD)
    assert ro.run_one(["claude"], {}, "Do it.", packet, out, 30)["ok"] is True


# C187: open("w") emptied the earlier answer before the new one was safely written.

def test_c187_failed_write_leaves_the_earlier_answer_whole(tmp_path, monkeypatch):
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


def test_c187_good_write_replaces_the_answer_and_leaves_nothing_else(tmp_path, monkeypatch):
    packet, folder = tmp_path / "p.md", tmp_path / "answers"
    folder.mkdir()
    out = folder / "p.answer.md"
    packet.write_text("a packet", encoding="utf-8")
    out.write_text("the earlier paid answer", encoding="utf-8")
    reply_with(monkeypatch, GOOD | {"result": "line one\nline two"})
    row = ro.run_one(["claude"], {}, "Do it.", packet, out, 30)
    assert row["ok"] is True and out.read_bytes() == b"line one\nline two"
    assert [p.name for p in folder.iterdir()] == ["p.answer.md"]


# C189: a limit was looked for only in the first 300 characters of an error result, and not at all in an incomplete answer.

def test_c189_limit_wording_past_300_characters_stops_the_run(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    message = "The request could not be completed. " + "detail " * 60 + "You have hit your usage limit."
    assert message.index("usage limit") > 300
    reply_with(monkeypatch, GOOD | {"is_error": True, "result": message}, code=1)
    row = ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)
    assert row["ok"] is False and row["limit_hit"] is True


def test_c189_incomplete_answer_reports_a_limit_from_stderr(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    reply_with(monkeypatch, GOOD, stderr="Claude usage limit reached. Your limit will reset at 9pm.", code=1)
    row = ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)
    assert "incomplete answer" in row["error"] and row["limit_hit"] is True


def test_c189_plain_failures_are_not_limits(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("a packet", encoding="utf-8")
    reply_with(monkeypatch, GOOD | {"stop_reason": "max_tokens"})
    assert ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)["limit_hit"] is False
    reply_with(monkeypatch, GOOD | {"is_error": True, "result": "Prompt is too long"}, code=1)
    assert ro.run_one(["claude"], {}, "Do it.", packet, tmp_path / "p.answer.md", 30)["limit_hit"] is False


# C190: --plan read every packet again with no handler, so a packet that went away gave a traceback.

def test_c190_plan_reports_a_packet_it_cannot_read(tmp_path, monkeypatch, capsys):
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


def test_c190_plan_sizes_an_oversized_packet_without_reading_it(tmp_path, monkeypatch, capsys):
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


# C191: a probes.jsonl that could not be written hid the paid probe's cost and its error behind a traceback.

@pytest.mark.parametrize("check,code", [({"input_tokens": 5, "cost_usd": 0.01}, 2),
                                        ({"error": "probe worker failed: boom", "limit_hit": True, "cost_usd": 0.01}, 11)])
def test_c191_unwritable_probe_log_still_reports_the_probe(tmp_path, monkeypatch, check, code):
    (tmp_path / "probes.jsonl").mkdir()   # opening it for append fails, as a locked or full file does
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: dict(check))
    said = []
    args = SimpleNamespace(timeout=30)
    assert ro.load_check(["claude"], {}, args, tmp_path, said.append) == code
    assert args.probe_cost == 0.01 and "probe cost $0.010000" in said
    assert any("probes.jsonl" in line for line in said), "the failed log write was not mentioned"
    if "error" in check:
        assert check["error"] in said


# C193: a row appended after a half-written line was glued to it, and neither could be parsed.

def test_c193_row_after_a_half_written_line_starts_on_its_own_line(tmp_path, monkeypatch):
    argv, out, _ = batch(tmp_path, monkeypatch)
    out.mkdir()
    (out / "results.jsonl").write_bytes(b'{"packet": "earlier.md", "ok": true}\n{"packet": "torn.md", "answ')
    assert ro.main(argv) == 0
    lines = (out / "results.jsonl").read_text(encoding="utf-8").split("\n")
    assert lines[1] == '{"packet": "torn.md", "answ', "the torn line must be left as it was"
    assert json.loads(lines[2])["ok"] is True and lines[3:] == [""]


def test_c193_whole_file_gets_no_blank_line(tmp_path, monkeypatch):
    argv, out, _ = batch(tmp_path, monkeypatch, count=2)
    assert ro.main(argv) == 0
    text = (out / "results.jsonl").read_text(encoding="utf-8")
    assert text.endswith("\n") and "" not in text.split("\n")[:-1] and len(rows_of(out)) == 2


# C197: an error in a job's bookkeeping reached future.result() and cancelled every queued packet without a row.

def test_c197_progress_line_error_does_not_cancel_the_other_packets(tmp_path, monkeypatch):
    argv, out, packets = batch(tmp_path, monkeypatch, count=3)
    monkeypatch.setattr(ro, "run_one", lambda cmd, env, steps, packet, answer, *rest: {
        "packet": str(packet), "answer": str(answer), "ok": True, **ro.receipt({}, []), "seconds": None})   # no usage block
    assert ro.main(argv) == 0
    assert [row["packet"] for row in rows_of(out)] == [str(p) for p in packets]


def test_c197_link_loop_at_an_earlier_answer_is_one_failed_row(tmp_path, monkeypatch):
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


# Sent back: the C180 refusal was raised below main() with no handler, so it reached the user as a traceback.

@pytest.mark.parametrize("extra", [[], ["--plan"], ["--contract"], ["--contract", "--plan"]])
def test_c180_refusal_is_a_usage_error_from_main_with_and_without_plan(tmp_path, monkeypatch, capsys, extra):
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


def test_c180_plan_and_run_still_work_through_a_shim_with_the_real_prompts(tmp_path, monkeypatch, capsys):
    argv, out, _ = batch(tmp_path, monkeypatch)
    monkeypatch.setattr(ro.shutil, "which", lambda name: r"C:\npm\claude.cmd")
    assert ro.main(argv + ["--plan"]) == 0 and json.loads(capsys.readouterr().out)["packets"] == 1
    assert ro.main(argv) == 0 and rows_of(out)[0]["ok"] is True


# Sent back: the limit detector reads the CLI's error channels only, so an answer that talks about limits is not one.

def test_c189_cut_off_answer_that_mentions_a_usage_limit_is_not_a_limit(tmp_path, monkeypatch):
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

def test_c187_part_file_name_is_no_longer_than_the_answer_name(tmp_path, monkeypatch):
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
