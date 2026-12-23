"""Faults the last reader found in the changes made for 2.7.2. Offline: no model is called."""
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import bare
import run_chain
import run_oneshot as ro
import run_tool_worker as tw
import test_review_bare_code_run_chain_17 as chains

NAMES = chains.NAMES


@pytest.mark.parametrize("error", [KeyboardInterrupt(), OSError("disk full")])
def test_a_stage_cut_short_is_reported_as_unknown_cost_not_as_nothing_spent(tmp_path, monkeypatch, capsys, error):
    chain, _, _ = chains.make(tmp_path, monkeypatch, done=False)

    def oneshot(stage="w1", n=3):
        chain.flight = dict(stage="w1", agents=3, ceiling_usd="0.35", unknown=4)   # as oneshot sets it before the launch
        raise error
    monkeypatch.setattr(chain, "begin", lambda start: None)
    monkeypatch.setattr(chain, "w1", oneshot)
    with pytest.raises(type(error)):
        chain.run_stages("w1", ["w1"])
    text = (chain.out / "STOPPED.md").read_text(encoding="utf-8")
    assert "0/3 answered" in text and "4 unknown" in text and "at most 0.35 dollars" in text


def test_oneshot_marks_the_stage_it_launches_as_running_until_its_receipts_are_counted(tmp_path, monkeypatch):
    source = Path(run_chain.__file__).read_text(encoding="utf-8")      # structural: the two ends of the mark
    assert source.index('self.flight = self.progress["in_flight"]') < source.index("rc = subprocess.run(cmd") \
        < source.index("self.spend.append(receipt)") < source.index("self.flight = None\n        self.progress.pop")


def test_a_report_that_is_missing_after_the_last_marker_stops_the_chain(tmp_path, monkeypatch):
    chain, _, _ = chains.make(tmp_path, monkeypatch, done=False)
    chains.at_w4(chain, monkeypatch, dropped=[{**chains.EDIT, "dropped": "x"}])
    reply = ("=== EDIT\nid: F1\npath: a.md\nline: 2\nrule: R1\nwhy: w\n--- before\nstep one\n--- after\n"
             "step 1\n=== FINAL\n=== END\n=== FINAL\n")
    monkeypatch.setattr(chain, "answer", lambda stage, stem: reply)
    with pytest.raises(run_chain.Stop) as stop:
        chain.w4()
    assert stop.value.code == 4


def test_a_blank_line_at_the_end_of_both_parts_adds_none_to_the_file(tmp_path, monkeypatch):
    chain, _, _ = chains.make(tmp_path, monkeypatch, done=False)
    block = "=== EDIT\nid: F1\npath: a.md\nline: 2\nrule: R\nwhy: w\n--- before\nstep one\n\n--- after\nstep 1\n\n=== END\n"
    good, dropped = chain.parse_edits(block, NAMES, "T")
    assert dropped == [] and (good[0]["before"], good[0]["after"]) == ("step one", "step 1")


def test_edits_are_listed_when_their_report_cannot_be_written(tmp_path, monkeypatch, capsys):
    chain, _, target = chains.make(tmp_path, monkeypatch)
    (chain.out / "final" / "APPLY.md").write_bytes(b"\xff\xfe not utf-8 \xff")
    monkeypatch.setattr(chain, "checked", lambda stages: {"attempt": "1"})
    assert chain.apply(target) == 0
    out = capsys.readouterr().out
    assert "applied      F1  a.md" in out and "report:" not in out


def test_no_packet_is_paid_for_when_the_output_folder_cannot_be_written(tmp_path, monkeypatch):
    (tmp_path / "probes.jsonl").mkdir()
    monkeypatch.setattr(ro, "probe", lambda cmd, env, timeout: {"cost_usd": 0.01, "input_tokens": 5})
    said = []
    assert ro.load_check(["claude"], {}, SimpleNamespace(timeout=30), tmp_path, said.append) == 2
    assert any("no packet was sent" in line for line in said)


def test_a_crlf_packet_that_fits_once_read_is_not_refused_by_its_size_on_disk(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ro, "CANNOT_FIT_BYTES", 1000)
    packet = tmp_path / "p.md"
    packet.write_bytes(b"x\r\n" * 340)                                 # 1,020 bytes on disk, 680 once read
    args = SimpleNamespace(contract=False, model="haiku")
    assert ro.show_plan(args, "do", [packet], 0.1, 1) == 0
    assert json.loads(capsys.readouterr().out)["too_large"] == []


@pytest.mark.skipif(os.name != "nt", reason="only Windows refuses to move a file another program holds")
def test_an_answer_whose_file_is_held_for_a_moment_is_kept(tmp_path, monkeypatch):
    packet = tmp_path / "p.md"
    packet.write_text("body", encoding="utf-8")
    said = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "the answer", "stop_reason": "end_turn"})
    monkeypatch.setattr(bare, "run_tree", lambda *a, **k: subprocess.CompletedProcess(a, 0, said, ""))
    real, calls = os.replace, []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) == 1:
            raise PermissionError(13, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(ro.os, "replace", replace)
    row = ro.run_one(["claude"], {}, "do", packet, tmp_path / "p.answer.md", 30)
    assert row["ok"] and (tmp_path / "p.answer.md").read_text(encoding="utf-8") == "the answer"


def test_the_earlier_answer_stays_when_this_run_could_not_write_its_own(tmp_path, monkeypatch):
    (tmp_path / "result.json").write_text('{"result": "earlier"}', encoding="utf-8")
    said = json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "new"})

    def run_tree(*args, **kwargs):
        (tmp_path / "result.json").mkdir()                             # the worker leaves a folder under that name
        return subprocess.CompletedProcess(args, 0, said, "")
    monkeypatch.setattr(tw, "run_tree", run_tree)
    row = tw.run_one(["claude"], tmp_path, "do", 30)
    assert "could not write" in json.dumps(row)
    assert json.loads((tmp_path / "prev-result.json").read_text(encoding="utf-8")) == {"result": "earlier"}


def test_a_govcloud_model_id_is_accepted():
    assert bare.check_model("us-gov.anthropic.claude-sonnet-4-5-20250929-v1:0")


def test_a_run_whose_reader_has_gone_keeps_its_exit_code():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import workflow\n"
            "class Runner:\n"
            "    def finish(self, code): print('{}'); return code\n"
            "sys.stdin.read(); sys.exit(workflow.report(Runner(), 3))\n")
    with subprocess.Popen([sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parent)],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        process.stdout.close()                                         # the reader has gone before anything is printed
        process.stdin.close()
        errors = process.stderr.read().decode("utf-8", "replace")
        assert process.wait(60) == 3, errors
    assert "report not finished" in errors and "Traceback" not in errors
