"""Offline tests for review items C153 to C165 in run_chain.py: config checks, receipts, the pick check, the bridge.

No model is called and nothing is spent: the only launcher started is a stub that prints one line and fails.
Run with: python -m pytest -q test_review_bare_code_run_chain_16.py
"""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import run_chain
from run_chain import Chain, Stop

PAGE = ("# A page\n"
        "Ask the user before you start because tokens cost money.\n"
        "same line\n")
WORDS = "Ask the user before you start because"


def args(**more):
    return SimpleNamespace(**{"launcher": None, "launcher_overhead_usd": None, "bridge": None, "live_index": None, **more})


def config(tmp_path, **changes):
    src = tmp_path / "source"
    (src / "pages").mkdir(parents=True, exist_ok=True)
    (src / "pages" / "a.md").write_text(PAGE, encoding="utf-8", newline="\n")
    (tmp_path / "RULES.md").write_text("R1. A rule.\n", encoding="utf-8")
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    cfg = {"source_root": "source", "workflows": [{"name": "A", "files": ["pages"]}], "rules_file": "RULES.md",
           "tiers": {n: dict(tier) for n in ("readers", "writers", "reviewers", "deciders")}, "output": "out"}
    cfg.update(changes)
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp_path / "chain.json"


# -- C153
@pytest.mark.parametrize("jobs", ["3", 2.7, True])
def test_c153_jobs_that_is_not_a_whole_number_is_refused(tmp_path, jobs):
    tier = {"model": "stub", "jobs": 1, "budget_usd": 0.1}
    tiers = {n: dict(tier) for n in ("readers", "writers", "reviewers", "deciders")}
    tiers["writers"]["jobs"] = jobs
    with pytest.raises(Stop) as stop:
        Chain(config(tmp_path, tiers=tiers), args())
    assert stop.value.code == 2 and "tiers.writers" in stop.value.why


def test_c153_whole_number_jobs_is_kept_as_an_int(tmp_path):
    c = Chain(config(tmp_path), args())
    assert all(type(t["jobs"]) is int for t in c.tiers.values())


# -- C154
def test_c154_badly_encoded_rules_file_is_named_as_the_rules_file(tmp_path):
    cfg = config(tmp_path)
    (tmp_path / "RULES.md").write_bytes(b"R1. caf\xe9 \xff\xfe\n")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "rules file" in stop.value.why
    assert "config is missing" not in stop.value.why


def test_c154_source_file_error_is_not_blamed_on_the_rules_file(tmp_path, monkeypatch):
    cfg = config(tmp_path)

    def broken(self, entries):
        raise PermissionError(13, "Permission denied", "pages/a.md")
    monkeypatch.setattr(Chain, "files_of", broken)
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "rules file" not in stop.value.why
    assert "pages/a.md" in stop.value.why


# -- C155
@pytest.mark.parametrize("entry", [".", "**/*.md"])
def test_c155_output_inside_the_source_root_does_not_block_a_later_run(tmp_path, entry):
    cfg = config(tmp_path, source_root=".", workflows=[{"name": "A", "files": [entry]}])
    cfg.write_text(json.dumps({k: v for k, v in json.loads(cfg.read_text(encoding="utf-8")).items() if k != "output"}),
                   encoding="utf-8")
    first = Chain(cfg, args()).slices
    # What an earlier run leaves behind in the default output folder.
    out = tmp_path / "chain-out"
    (out / "src" / "source" / "pages").mkdir(parents=True)
    (out / "src" / "source" / "pages" / "a.md").write_text(PAGE, encoding="utf-8")
    (out / "progress.json").write_text("{}", encoding="utf-8")
    (out / "w1" / "packets").mkdir(parents=True)
    (out / "w1" / "packets" / "A1-1.md").write_text("packet\n", encoding="utf-8")
    later = Chain(cfg, args()).slices
    assert later == first
    assert not [f for f in later["A1"] if f.startswith("chain-out/")]


def test_c155_an_input_named_inside_the_output_folder_is_still_refused(tmp_path):
    cfg = config(tmp_path, source_root=".", output="out", workflows=[{"name": "A", "files": ["out/x.md"]}])
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.md").write_text("x\n", encoding="utf-8")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert "separate output folder" in stop.value.why


@pytest.mark.parametrize("entry", [".", "**/*.md"])
def test_c155_output_folder_that_holds_real_inputs_is_still_refused(tmp_path, entry):
    # "docs" is no earlier run's output: it has no progress record, so its pages are inputs and the run must not go on.
    cfg = config(tmp_path, source_root=".", output="docs", workflows=[{"name": "A", "files": [entry]}])
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "x.md").write_text("a real input\n", encoding="utf-8")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "separate output folder" in stop.value.why


@pytest.mark.parametrize("output", ["source", "."])
def test_c155_output_that_is_or_holds_the_source_root_gets_the_output_folder_message(tmp_path, output):
    cfg = config(tmp_path, output=output)
    # Even with a progress record there: the root is never inside its own output.
    (tmp_path / output / "progress.json").write_text("{}", encoding="utf-8")
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "separate output folder" in stop.value.why


# -- C156
@pytest.mark.parametrize("entry", ["{root}/docs/*.md", "/docs/*.md"])
def test_c156_absolute_pattern_is_a_config_error_not_a_traceback(tmp_path, entry):
    # {root} is absolute on every system; "C:/docs" would be a relative pattern on POSIX.
    entry = entry.format(root=tmp_path.resolve().as_posix())
    assert os.path.isabs(entry) or entry.startswith("/")
    cfg = config(tmp_path, workflows=[{"name": "A", "files": [entry]}])
    with pytest.raises(Stop) as stop:
        Chain(cfg, args())
    assert stop.value.code == 2 and "bad value" in stop.value.why


# -- C157
def test_c157_pattern_that_also_matches_a_folder_takes_only_the_files(tmp_path):
    cfg = config(tmp_path, workflows=[{"name": "A", "files": ["pages/*"]}])
    (tmp_path / "source" / "pages" / "sub").mkdir()
    (tmp_path / "source" / "pages" / "sub" / "deep.md").write_text("deep\n", encoding="utf-8")
    assert Chain(cfg, args()).slices == {"A1": ["pages/a.md"]}


# -- C158
def started(tmp_path):
    c = Chain(config(tmp_path), args())
    c.snapshot(fresh=True)
    (c.out / "w1" / "packets").mkdir(parents=True)
    (c.out / "w1" / "packets" / "A1-1.md").write_text("packet\n", encoding="utf-8")
    (c.out / "progress.json").write_text(json.dumps({"inputs": c.inputs(c.snap), "completed": {"w1": "0" * 64}}),
                                         encoding="utf-8")
    return c


def test_c158_missing_file_of_a_completed_stage_reads_as_incomplete(tmp_path):
    c = started(tmp_path)          # w1 is recorded, but picks.json and results.jsonl are gone
    with pytest.raises(Stop) as stop:
        c.checked(["w1"])
    assert stop.value.code == 2 and "incomplete or changed w1" in stop.value.why


def test_c158_missing_snapshot_file_reads_as_changed(tmp_path):
    c = started(tmp_path)
    (c.snap / "pages" / "a.md").unlink()
    with pytest.raises(Stop) as stop:
        c.checked(["w1"])
    assert stop.value.code == 2 and "Start from w1" in stop.value.why


# -- C160
@pytest.mark.parametrize("ch", ["\u2028", "\u2029", "\x85"])
def test_c160_receipt_with_a_raw_line_separator_stays_one_receipt(tmp_path, ch):
    p = tmp_path / "results.jsonl"
    row = {"packet": "A.md", "ok": False, "error": f"first{ch}second"}
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\r\n\r\n" + json.dumps({"packet": "B.md"}) + "\n")
    assert Chain.receipts(p) == [row, {"packet": "B.md"}]


# -- C161
def test_c161_failed_w4_launch_prints_the_launch_log_tail(tmp_path, capsys):
    stub = tmp_path / "boom.py"
    stub.write_text("import sys\nprint('LAUNCHER BOOM 4711')\nsys.exit(1)\n", encoding="utf-8")
    c = Chain(config(tmp_path), args(launcher=str(stub), launcher_overhead_usd=0.0))
    (c.out / "w4" / "packets").mkdir(parents=True)
    (c.out / "w4" / "packets" / "A.md").write_text("packet\n", encoding="utf-8")
    c.progress = {"attempt": "1", "inputs": None, "completed": {}}
    with pytest.raises(Stop) as stop:
        c.oneshot("w4", 1)
    assert stop.value.code == 4 and "incomplete deciders: A" in stop.value.why
    assert "LAUNCHER BOOM 4711" in capsys.readouterr().out


def test_c161_launch_log_that_is_gone_keeps_the_incomplete_deciders_message(tmp_path, monkeypatch):
    stub = tmp_path / "boom.py"
    stub.write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    c = Chain(config(tmp_path), args(launcher=str(stub), launcher_overhead_usd=0.0))
    (c.out / "w4" / "packets").mkdir(parents=True)
    (c.out / "w4" / "packets" / "A.md").write_text("packet\n", encoding="utf-8")
    c.progress = {"attempt": "1", "inputs": None, "completed": {}}
    real = Chain.receipts

    def log_removed(path):          # a cleaner takes the log between the launch and the report
        (c.out / "w4" / "launch.log").unlink(missing_ok=True)
        return real(path)
    monkeypatch.setattr(Chain, "receipts", staticmethod(log_removed))
    with pytest.raises(Stop) as stop:
        c.oneshot("w4", 1)
    assert stop.value.code == 4 and "incomplete deciders: A" in stop.value.why


# -- C162, C163
def local(tmp_path, page):
    c = Chain(config(tmp_path), args())
    c.snap.mkdir(parents=True)
    (c.snap / "pages").mkdir()
    (c.snap / "pages" / "a.md").write_text(page, encoding="utf-8", newline="\n")
    return c


@pytest.mark.parametrize("int_limit", [True, False])
def test_c162_line_field_with_thousands_of_digits_drops_the_pick(tmp_path, int_limit):
    c = local(tmp_path, PAGE)
    # Python 3.10 has no limit on int(): with it lifted here, the pick must be dropped all the same.
    lift = not int_limit and hasattr(sys, "set_int_max_str_digits")
    before = sys.get_int_max_str_digits() if lift else None
    if lift:
        sys.set_int_max_str_digits(0)
    try:
        got = c.locate("A1", "pages/a.md", "9" * 5000, WORDS)
    finally:
        if lift:
            sys.set_int_max_str_digits(before)
    assert got is None
    assert c.locate("A1", "pages/a.md", "2", WORDS) == ("pages/a.md", 2)


def test_c163_pick_with_no_line_number_and_two_places_is_dropped(tmp_path):
    c = local(tmp_path, PAGE + "filler\n" * 6 + "Ask the user before you start because it is polite.\n")
    assert c.locate("A1", "pages/a.md", "none", WORDS) is None
    # One place only: the words alone are enough.
    assert c.locate("A1", "pages/a.md", "none", "because tokens cost money") == ("pages/a.md", 2)
    # A number still pins the nearer place.
    assert c.locate("A1", "pages/a.md", "9", WORDS) == ("pages/a.md", 10)


# -- C164, C165
def bridged(tmp_path):
    c = Chain.__new__(Chain)
    c.args = SimpleNamespace(bridge=str(tmp_path / "bridge.py"), live_index=str(tmp_path / "live"))
    c.bridge_failures = []
    return c


def says(text, code):
    def call(index, path, payload):
        print(text)
        sys.exit(code)
    return SimpleNamespace(call=call)


def test_c164_busy_holder_in_process_drops_the_pick_and_goes_on(tmp_path):
    c = bridged(tmp_path)
    busy = says(json.dumps({"live": True, "busy": True, "note": "the holder did not answer in time; ask again"}), 3)
    assert c.confirm_in_process(busy, "pages/a.md", 2, WORDS) is False
    assert [(f["path"], f["line"]) for f in c.bridge_failures] == [("pages/a.md", 2)]
    assert "timed out" in c.bridge_failures[0]["reason"]


def test_c164_answer_that_comes_after_120_s_is_dropped_as_by_process(tmp_path, monkeypatch):
    c = bridged(tmp_path)
    clock = iter([1000.0, 1130.0])
    monkeypatch.setattr(run_chain.time, "monotonic", lambda: next(clock, 1130.0))
    late = SimpleNamespace(call=lambda index, path, payload: {"confirmed": True})
    assert c.confirm_in_process(late, "pages/a.md", 2, WORDS) is False
    assert len(c.bridge_failures) == 1 and "timed out" in c.bridge_failures[0]["reason"]


def test_c164_answer_in_time_is_still_taken(tmp_path):
    c = bridged(tmp_path)
    quick = SimpleNamespace(call=lambda index, path, payload: {"confirmed": True})
    assert c.confirm_in_process(quick, "pages/a.md", 2, WORDS) is True and c.bridge_failures == []


def test_c164_index_that_is_not_live_still_stops_the_run(tmp_path):
    c = bridged(tmp_path)
    with pytest.raises(Stop) as stop:
        c.confirm_in_process(says(json.dumps({"live": False, "note": "no LIVE.json"}), 3), "pages/a.md", 2, WORDS)
    assert stop.value.code == 5 and c.bridge_failures == []


def test_c165_words_with_a_nul_drop_the_pick_by_process(tmp_path):
    c = bridged(tmp_path)
    Path(c.args.bridge).write_text("print('CONFIRMED')\n", encoding="utf-8")
    assert c.confirm_by_process("pages/a.md", 2, "words with a \0 nul inside them") is False
    assert len(c.bridge_failures) == 1 and "could not start" in c.bridge_failures[0]["reason"]


def test_c165_bridge_that_cannot_start_drops_the_pick(tmp_path, monkeypatch):
    c = bridged(tmp_path)

    def too_long(*a, **k):
        raise OSError(206, "The filename or extension is too long")
    monkeypatch.setattr(run_chain.subprocess, "run", too_long)
    assert c.confirm_by_process("pages/a.md", 2, WORDS) is False
    assert len(c.bridge_failures) == 1 and "could not start" in c.bridge_failures[0]["reason"]
