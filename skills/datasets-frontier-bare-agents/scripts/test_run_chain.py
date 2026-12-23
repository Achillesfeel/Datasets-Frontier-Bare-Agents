"""Offline tests for run_chain.py: the cap, the pick check, the edit check, apply, and the bridge.

No model is called: --launcher points the chain at a stub that writes canned answers, and --bridge at a stub
bridge that logs what it was asked. Run with: python -m pytest -q test_run_chain.py
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CHAIN = HERE / "run_chain.py"
# A name after author or owner in the forms Python files use: __author__ = "Name", author: 'Name', # Author: Name.
# Only the keyword ignores case; the name must still start with a capital, so prose such as "the owner: any" passes.
PERSON = re.compile(r"""(?i:author|owner)_*\s*[:=]\s*["']?[A-Z][a-z]+""")

# The stub launcher: takes run_oneshot.py's flags, logs them, and writes one answer for each packet.
STUB = r'''
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
val = lambda f: a[a.index(f) + 1]
packets, out = Path(val("--packets-dir")), Path(val("--out-dir"))
stage = out.parent.name
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"stage": stage, "argv": a}) + "\n")
answers = json.loads(Path(os.environ["STUB_ANSWERS"]).read_text(encoding="utf-8"))
out.mkdir(parents=True, exist_ok=True)
for p in sorted(packets.glob("*.md")):
    (out / (p.stem + ".answer.md")).write_text(answers.get(stage + "/" + p.stem, "DONE 0"), encoding="utf-8")
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"packet": str(p), "ok": True, "cost_usd": 0.01}) + "\n")
'''

# The stub bridge: logs its arguments; confirms only words holding "not on that line" (which the script's own
# check would throw out), so a pick that gets through proves the bridge ruled.
BRIDGE = r'''
import json, os, sys
with open(os.environ["STUB_BRIDGE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
print("CONFIRMED on that exact line: ok" if "not on that line" in sys.argv[-1] else "NOT CONFIRMED: no")
'''

PAGE = ("# A page\n"
        "Ask the user before you start because tokens cost money.\n"
        "same line\n"
        "same line\n"
        "The end of the page is here.\n")

GOOD_PICK = "PICK @@ pages/a.md @@ 2 @@ Ask the user before you start because @@ R1 @@ asks for no reason"
BAD_PICK = "PICK @@ pages/a.md @@ 2 @@ these words are not on that line at all @@ R1 @@ made up"


def edit(before, after, eid=None):
    head = f"id: {eid}\n" if eid else ""
    return f"=== EDIT\n{head}path: pages/a.md\nline: 2\nrule: R1\nwhy: because\n--- before\n{before}\n--- after\n{after}\n=== END\n"


ANSWERS = {
    "w1/A1-1": GOOD_PICK + "\n" + BAD_PICK + "\nDONE 2",
    "w2/A1": edit("Ask the user before you start because tokens cost money.", "Start.") + edit("same line", "other line")
             + "DONE 2 edits, 0 notes",
    "w3/A-1": "REVIEW @@ E-A1-01 @@ ACCEPT @@ fine\nDONE.",
    "w3/A-2": "REVIEW @@ E-A1-01 @@ ACCEPT @@ fine\nDONE.",
    "w4/A": edit("Ask the user before you start because tokens cost money.", "Start now.", "E-A1-01")
            + "\n=== FINAL\nkept 1, changed 1, dropped 1, added 0\n",
}


@pytest.fixture
def job(tmp_path):
    src = tmp_path / "source"
    (src / "pages").mkdir(parents=True)
    (src / "pages" / "a.md").write_text(PAGE, encoding="utf-8", newline="\n")
    (tmp_path / "RULES.md").write_text("R1. Do not ask before starting only because of cost.\n", encoding="utf-8")
    (tmp_path / "stub_launcher.py").write_text(STUB, encoding="utf-8")
    (tmp_path / "stub_bridge.py").write_text(BRIDGE, encoding="utf-8")
    (tmp_path / "answers.json").write_text(json.dumps(ANSWERS), encoding="utf-8")
    cfg = {
        "source_root": "source",
        "workflows": [{"name": "A", "files": ["pages"]}],
        "rules_file": "RULES.md",
        "tiers": {
            "readers": {"model": "haiku", "lenses": 2, "jobs": 2, "budget_usd": 0.1},
            "writers": {"model": "sonnet", "jobs": 1, "budget_usd": 0.1},
            "reviewers": {"model": "opus", "lenses": 2, "jobs": 2, "budget_usd": 0.1},
            "deciders": {"model": "opus", "jobs": 1, "budget_usd": 0.1, "effort": "medium"},
        },
        "output": "out",
    }
    (tmp_path / "chain.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp_path


def run(job, *args, cfg_name="chain.json"):
    env = {**os.environ, "PYTHONUTF8": "1", "STUB_LOG": str(job / "launch.log"),
           "STUB_ANSWERS": str(job / "answers.json"), "STUB_BRIDGE_LOG": str(job / "bridge.log")}
    cmd = [sys.executable, str(CHAIN), *args[:1], str(job / cfg_name), *args[1:],
           "--launcher", str(job / "stub_launcher.py")]
    r = subprocess.run(cmd, check=False, capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
                       stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def launches(job):
    p = job / "launch.log"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def test_help_has_two_examples():
    # UTF-8 both ways, as in run(): a help character outside the Windows code page must not decide this test
    r = subprocess.run(check=False, args=[sys.executable, str(CHAIN), "--help"], capture_output=True, text=True,
                       encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=60)
    assert r.returncode == 0
    assert len(re.findall(r"(?m)^\s+python run_chain\.py ", r.stdout)) >= 2


def test_over_the_cap_starts_nothing_and_exits_3(job):
    cfg = json.loads((job / "chain.json").read_text(encoding="utf-8"))
    for t in cfg["tiers"].values():
        t["budget_usd"] = 1          # 2 + 1 + 2 + 1 agents at 1 each: 6, over the default cap of 5
    (job / "big.json").write_text(json.dumps(cfg), encoding="utf-8")
    code, out = run(job, "run", cfg_name="big.json")
    assert code == 3, out
    assert "cap" in out
    assert launches(job) == []
    assert not (job / "out" / "w1").exists()
    code, out = run(job, "run", "--over-cap-ok", cfg_name="big.json")
    assert code == 0, out
    assert [l["stage"] for l in launches(job)] == ["w1", "w2", "w3", "w4"]


def test_a_raised_cap_lets_it_run(job):
    cfg = json.loads((job / "chain.json").read_text(encoding="utf-8"))
    for t in cfg["tiers"].values():
        t["budget_usd"] = 1
    (job / "big.json").write_text(json.dumps(cfg), encoding="utf-8")
    code, out = run(job, "run", "--cap-usd", "6", cfg_name="big.json")
    assert code == 3 and launches(job) == [] and "6.20" in out
    code, out = run(job, "run", "--cap-usd", "6.20", cfg_name="big.json")
    assert code == 0, out


def test_every_agent_goes_through_the_launcher_with_low_effort_by_default(job):
    code, out = run(job, "run")
    assert code == 0, out
    rows = {l["stage"]: l["argv"] for l in launches(job)}
    assert set(rows) == {"w1", "w2", "w3", "w4"}
    for stage in ("w1", "w2", "w3"):
        assert rows[stage][rows[stage].index("--effort") + 1] == "low"
    assert rows["w4"][rows["w4"].index("--effort") + 1] == "medium"
    assert rows["w1"][rows["w1"].index("--model") + 1] == "haiku"
    assert rows["w1"][rows["w1"].index("--budget-usd") + 1] == "0.1"


def test_a_pick_with_wrong_words_is_thrown_out(job):
    code, out = run(job, "run")
    assert code == 0, out
    picks = json.loads((job / "out" / "w1" / "picks.json").read_text(encoding="utf-8"))
    assert [p["words"] for p in picks["A1"]] == ["Ask the user before you start because"]
    summary = (job / "out" / "final" / "SUMMARY.md").read_text(encoding="utf-8")
    assert "2 handed back, 1 confirmed" in summary


def test_an_edit_whose_before_is_there_twice_is_thrown_out(job):
    code, out = run(job, "run")
    assert code == 0, out
    edits = json.loads((job / "out" / "w2" / "edits.json").read_text(encoding="utf-8"))["A1"]
    assert [e["before"] for e in edits["edits"]] == ["Ask the user before you start because tokens cost money."]
    assert [e["before"] for e in edits["dropped"]] == ["same line"]
    assert "2 times" in edits["dropped"][0]["dropped"]


def test_apply_changes_the_target_and_reports(job):
    code, out = run(job, "run")
    assert code == 0, out
    target = job / "target"
    shutil.copytree(job / "source", target)
    code, out = run(job, "apply", "--target", str(target))
    assert code == 0, out
    assert (target / "pages" / "a.md").read_text(encoding="utf-8") == PAGE.replace(
        "Ask the user before you start because tokens cost money.", "Start now.")
    assert (job / "source" / "pages" / "a.md").read_text(encoding="utf-8") == PAGE
    report = (job / "out" / "final" / "APPLY.md").read_text(encoding="utf-8")
    assert "applied" in report and "E-A1-01" in report and "pages/a.md" in report
    assert "1 applied, 0 not" in out


def test_apply_reports_an_edit_that_no_longer_fits(job):
    code, out = run(job, "run")
    assert code == 0, out
    target = job / "target"
    shutil.copytree(job / "source", target)
    (target / "pages" / "a.md").write_text("changed since\n", encoding="utf-8")
    code, out = run(job, "apply", "--target", str(target))
    assert code == 1, out
    assert "NOT APPLIED" in (job / "out" / "final" / "APPLY.md").read_text(encoding="utf-8")


def test_the_bridge_is_used_when_given(job):
    live = job / "live"
    live.mkdir()
    code, out = run(job, "run", "w1", "--live-index", str(live), "--bridge", str(job / "stub_bridge.py"))
    assert code == 0, out
    calls = [json.loads(l) for l in (job / "bridge.log").read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    assert all(c[:3] == [str(live), "confirm", "pages/a.md"] and c[3] == "2" for c in calls)
    picks = json.loads((job / "out" / "w1" / "picks.json").read_text(encoding="utf-8"))
    # The stub bridge reverses the script's own verdict, so only its pick is kept.
    assert [p["words"] for p in picks["A1"]] == ["these words are not on that line at all"]


def test_the_bridge_needs_the_live_index_too(job):
    code, out = run(job, "run", "--bridge", str(job / "stub_bridge.py"))
    assert code == 2, out
    assert launches(job) == []


def test_dry_starts_nothing_and_names_the_launcher_beside_the_script(job):
    env = {**os.environ, "PYTHONUTF8": "1"}
    r = subprocess.run(check=False, args=[sys.executable, str(CHAIN), "dry", str(job / "chain.json")], capture_output=True, text=True,
                       encoding="utf-8", env=env, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert str(HERE / "run_oneshot.py") in r.stdout
    assert "6 agents" in r.stdout
    assert not (job / "out" / "w1").exists()


def test_dry_leaves_no_snapshot_and_rerun_reads_changes(job):
    assert run(job, "dry")[0] == 0
    assert not (job/"out").exists()
    assert run(job, "run")[0] == 0
    (job/"source/pages/a.md").write_text("Fresh source\n")
    assert run(job, "run")[0] == 0
    assert "Fresh source" in (job/"out/w1/packets/A1-1.md").read_text()
    # 4 stages, then 3: on the fresh source the writer's edit no longer fits, so no reviewer is started.
    assert [json.loads(l)["stage"] for l in (job/"out/spend.jsonl").read_text().splitlines()] == [
        "w1", "w2", "w3", "w4", "w1", "w2", "w4"]
    assert "# REVIEW 1\n(no reviewer was started" in (job/"out/w4/packets/A.md").read_text()
    assert len(list((job/"out/previous").glob("*/w1/answers/results.jsonl"))) == 1


def test_all_failed_stops_before_next_tier(job):
    stub = STUB.replace('"ok": True', '"ok": False') + '\nsys.exit(10)\n'
    (job/'stub_launcher.py').write_text(stub)
    code, out = run(job, 'run')
    assert code == 4 and "no successful answers" in out
    assert [r['stage'] for r in launches(job)] == ['w1']
    assert not (job/'out/final/A-FINAL.md').exists()


def test_only_successful_readers_contribute_to_partial_run(job):
    stub = STUB.replace('"ok": True', '"ok": p.stem != "A1-1"') + '\nif stage=="w1": sys.exit(10)\n'
    (job/'stub_launcher.py').write_text(stub)
    code, out = run(job, 'run')
    assert code == 6, out     # the chain still runs to its end, but a failed reader is not a clean pass
    assert json.loads((job/'out/w1/picks.json').read_bytes()) == {'A1': []}
    assert len(launches(job)) == 4


def test_failed_decider_is_not_a_blank_success(job):
    stub = STUB.replace('"ok": True', '"ok": stage != "w4"') + '\nif stage=="w4": sys.exit(10)\n'
    (job/'stub_launcher.py').write_text(stub)
    assert run(job, 'run')[0] == 4
    assert not (job/'out/final/A-FINAL.md').exists()


def two_workflows(job):
    config = json.loads((job / "chain.json").read_text())
    (job / "source/b.md").write_text(PAGE)
    config["workflows"].append({"name": "B", "files": ["b.md"]})
    (job / "chain.json").write_text(json.dumps(config))
    (job / "answers.json").write_text(json.dumps({
        **ANSWERS, "w2/B1": ANSWERS["w2/A1"].replace("pages/a.md", "b.md"),
        "w4/B": ANSWERS["w4/A"].replace("pages/a.md", "b.md")
    }))
    shutil.copytree(job / "source", job / "target")


def test_partial_deciders_leave_no_publication_even_when_failed_text_looks_valid(job):
    two_workflows(job)
    stub = STUB.replace('"ok": True', '"ok": p.stem != "B"') + '\nif stage=="w4": sys.exit(10)\n'
    (job / "stub_launcher.py").write_text(stub)
    rc, text = run(job, "run")
    # the whole line: one capital B is in every packet name and path
    assert rc == 4 and re.search(r"(?m)^run_chain: incomplete deciders: B$", text), text
    assert not list((job / "out/final").glob("*-edits.json"))
    assert run(job, "apply", "--target", str(job / "target"))[0] != 0
    assert (job / "target/pages/a.md").read_text() == PAGE


@pytest.mark.parametrize("bad", ["", "interrupted", "=== FINAL\n  "])
def test_missing_or_incomplete_decision_is_not_approval(job, bad):
    (job / "answers.json").write_text(json.dumps({**ANSWERS, "w4/A": bad}))
    assert run(job, "run")[0] == 4
    assert not (job / "out/final/A-edits.json").exists()


def test_apply_preflights_every_workflow_before_first_write(job):
    two_workflows(job)
    assert run(job, "run")[0] == 0
    (job / "out/final/B-edits.json").write_text('{"edits": []}')
    assert run(job, "apply", "--target", str(job / "target"))[0] != 0
    assert (job / "target/pages/a.md").read_text() == PAGE


def test_failed_resume_archives_downstream_and_refuses_old_final(job):
    two_workflows(job)
    assert run(job, "run")[0] == 0
    (job / "stub_launcher.py").write_text(STUB + "\nif stage == 'w2': sys.exit(12)\n")
    assert run(job, "run", "w2")[0] == 4
    old, = (job / "out/previous").glob("*/final")
    assert (old.parent / "w4/answers/A.answer.md").is_file()
    assert not (job / "out/w4").exists()
    shutil.copytree(old, job / "out/final", dirs_exist_ok=True)
    assert run(job, "apply", "--target", str(job / "target"))[0] != 0
    assert run(job, "run", "w4")[0] != 0
    assert len(launches(job)) == 5
    assert (job / "target/pages/a.md").read_text() == PAGE
    (job / "stub_launcher.py").write_text(STUB)
    assert run(job, "run", "w2")[0] == 0
    assert run(job, "apply", "--target", str(job / "target"))[0] == 0
    assert "Start now." in (job / "target/b.md").read_text()


def test_interruption_before_old_final_moves_already_blocks_apply(job, monkeypatch):
    two_workflows(job)
    assert run(job, "run")[0] == 0
    spec = importlib.util.spec_from_file_location("chain_trial", CHAIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    old = job / "out/final"
    rename = Path.rename

    def interrupt(path, target):
        if path == old:
            raise KeyboardInterrupt
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", interrupt)
    with pytest.raises(KeyboardInterrupt):
        module.main(["run", str(job / "chain.json"), "w4", "--launcher", str(job / "stub_launcher.py")])
    assert (old / "A-edits.json").is_file()
    assert run(job, "apply", "--target", str(job / "target"))[0] != 0
    assert (job / "target/pages/a.md").read_text() == PAGE


def test_missing_decider_receipt_or_duplicate_cannot_be_replaced_by_other_workflow(job):
    two_workflows(job)
    (job / "stub_launcher.py").write_text(STUB.replace(
        '"packet": str(p)', '"packet": str(p.with_name("A.md")) if stage == "w4" else str(p)'))
    assert run(job, "run")[0] == 4
    assert not (job / "out/final").exists()


def test_no_output_publication_after_source_changed_during_decision(job):
    (job / "stub_launcher.py").write_text(STUB + """
if stage == "w4":
    (out.parents[2] / "source/pages/a.md").write_text("new source")
""")
    assert run(job, "run")[0] != 0
    assert not (job / "out/final").exists()


@pytest.mark.parametrize("changed", ["source/pages/a.md", "out/src/pages/a.md", "out/w2/edits.json", "RULES.md"])
def test_stale_source_or_prerequisite_stops_before_paid_resume(job, changed):
    assert run(job, "run")[0] == 0
    if changed.endswith(".json"):   # still what w3 can read, so only the staleness check can refuse it, never the parser
        edits = json.loads((job / changed).read_text(encoding="utf-8"))
        edits["A1"]["notes"].append("changed")
        (job / changed).write_text(json.dumps(edits), encoding="utf-8")
    else:
        (job / changed).write_text("changed")
    rc, text = run(job, "run", "w3")
    want = "incomplete or changed w2" if changed.endswith(".json") else "source, snapshot or rules changed"
    assert rc == 2 and "run_chain: " + want in text, text
    assert len(launches(job)) == 4


def test_overhead_is_explicit_and_built_in_probe_cannot_be_waived(job):
    rc, text = run(job, "dry", "w3", "--launcher-overhead-usd", "0")
    assert rc == 0 and "3 agents" in text and "0.30 dollars" in text, text
    assert run(job, "run", "--launcher-overhead-usd", "0", "--cap-usd", "0.6")[0] == 0
    rows = [json.loads(line) for line in (job / "out/spend.jsonl").read_text().splitlines()]
    assert all(r["unknown"] == 0 and r["answered"] == r["agents"] for r in rows)
    rc, _ = run(job, "dry", "--launcher-overhead-usd", "-0.01")
    assert rc == 2
    cmd = [sys.executable, str(CHAIN), "dry", str(job / "chain.json"),
           "--launcher", str(HERE / "run_oneshot.py")]
    utf8 = {"encoding": "utf-8", "env": {**os.environ, "PYTHONUTF8": "1"}}
    dry = subprocess.run(cmd, capture_output=True, text=True, check=True, **utf8)
    assert "4 probes" in dry.stdout and "0.80 dollars" in dry.stdout
    assert subprocess.run(cmd + ["--launcher-overhead-usd", "0"], capture_output=True, **utf8).returncode == 2


def test_missing_receipts_and_costs_stay_unknown(job):
    stub = STUB.replace('"cost_usd": 0.01', '"cost_usd": None')
    stub = stub.replace('for p in sorted(packets.glob("*.md")):', 'for p in sorted(packets.glob("*.md"))[:1]:')
    (job / "stub_launcher.py").write_text(stub)
    assert run(job, "run")[0] == 6    # a missing receipt is a failed agent
    first = json.loads((job / "out/spend.jsonl").read_text().splitlines()[0])
    assert (first["answered"], first["agents"], first["missing"], first["unknown"]) == (1, 2, 1, 3)


def test_cost_receipts_record_probes_and_explicit_unknowns(job):
    stub = STUB.replace('"cost_usd": 0.01', '"cost_usd": 0.01, "cost_known": p.stem != "A1-1"')
    (job / "stub_launcher.py").write_text(stub + """
(out / "probes.jsonl").write_text(json.dumps({"ok": True, "cost_usd": 0.02}))
""")
    assert run(job, "run")[0] == 0
    first = json.loads((job / "out/spend.jsonl").read_text().splitlines()[0])
    assert (first["probes"], first["unknown"], first["reported_usd"]) == (1, 1, 0.03)
    summary = (job / "out/final/SUMMARY.md").read_text()
    assert "6/6 answered, 4 probes reported, 0.130000 dollars reported, 1 unknown" in summary


def test_subcent_over_cap_and_bad_amounts_stop_before_launch(job):
    code, text = run(job, "run", "--cap-usd", "0.7999999999")
    assert code == 3, text
    for flag in ("--cap-usd", "--launcher-overhead-usd"):
        for bad in ("nan", "inf", "-1"):
            assert run(job, "run", flag, bad)[0] == 2
    assert launches(job) == []


@pytest.mark.parametrize("amount", [True, 0, -1, float("inf"), float("nan")])
def test_bad_tier_budget_never_launches(job, amount):
    cfg = json.loads((job / "chain.json").read_text())
    cfg["tiers"]["writers"]["budget_usd"] = amount
    (job / "chain.json").write_text(json.dumps(cfg))
    assert run(job, "run")[0] == 2
    assert not launches(job)


def spend_rows(job):
    return [json.loads(line) for line in (job / "out/spend.jsonl").read_text().splitlines()]


def test_no_edits_starts_no_reviewer_or_decider(job):
    """B2-1: writers found nothing to edit, so nothing is paid for review or decision."""
    note = "NOTE @@ pages/a.md @@ 5 @@ the owner must choose a heading"
    (job / "answers.json").write_text(json.dumps({**ANSWERS, "w2/A1": note + "\nDONE 0 edits, 1 notes"}))
    code, out = run(job, "run")
    assert code == 0, out
    assert [l["stage"] for l in launches(job)] == ["w1", "w2"]
    assert [r["stage"] for r in spend_rows(job)] == ["w1", "w2"]
    assert not (job / "out/w3/packets").exists() and not (job / "out/w4/packets").exists()
    assert json.loads((job / "out/final/A-edits.json").read_text()) == {"edits": [], "dropped": []}
    final = (job / "out/final/A-FINAL.md").read_text()
    assert "No decider was started" in final and "the owner must choose a heading" in final
    summary = (job / "out/final/SUMMARY.md").read_text()
    assert "no reviewer started for workflow A" in summary and "no decider started" in summary
    shutil.copytree(job / "source", job / "target")
    code, out = run(job, "apply", "--target", str(job / "target"))
    assert code == 0 and "0 applied, 0 not" in out, out


def test_only_workflows_with_edits_get_reviewers_and_deciders(job):
    """B2-1: one workflow with edits, one without: the count and each stage's cap cover only the first."""
    config = json.loads((job / "chain.json").read_text())
    (job / "source/b.md").write_text(PAGE)
    config["workflows"].append({"name": "B", "files": ["b.md"]})
    (job / "chain.json").write_text(json.dumps(config))
    code, out = run(job, "run")
    assert code == 0, out
    rows = {r["stage"]: r for r in spend_rows(job)}
    assert (rows["w3"]["agents"], rows["w4"]["agents"]) == (2, 1)
    assert sorted(p.name for p in (job / "out/w3/packets").glob("*.md")) == ["A-1.md", "A-2.md"]
    assert sorted(p.name for p in (job / "out/w4/packets").glob("*.md")) == ["A.md"]
    assert json.loads((job / "out/final/B-edits.json").read_text()) == {"edits": [], "dropped": []}
    progress = json.loads((job / "out/progress.json").read_text())
    assert set(progress["completed"]) == {"w1", "w2", "w3", "w4", "final"}


def test_a_failed_reviewer_reaches_the_decider_marked_and_the_exit_is_not_0(job):
    """B2-4: a lens that failed is not a blank review, and the chain says it ran with a failure."""
    stub = STUB.replace('"ok": True', '"ok": not (stage == "w3" and p.stem == "A-2")') + '\nif stage == "w3": sys.exit(10)\n'
    (job / "stub_launcher.py").write_text(stub)
    code, out = run(job, "run")
    assert code == 6, out
    packet = (job / "out/w4/packets/A.md").read_text()
    assert "# REVIEW 2\n(this reviewer failed" in packet
    assert "# REVIEW 1\nREVIEW @@ E-A1-01 @@ ACCEPT" in packet
    summary = (job / "out/final/SUMMARY.md").read_text()
    assert summary.startswith("# The chain: the chain ran with 1 failed agent")
    shutil.copytree(job / "source", job / "target")
    assert run(job, "apply", "--target", str(job / "target"))[0] == 0


def test_a_failed_reader_is_named_in_the_writer_packet(job):
    """B2-4: a reader that failed must not read as 'the readers flagged nothing here'."""
    stub = STUB.replace('"ok": True', '"ok": p.stem != "A1-2"') + '\nif stage == "w1": sys.exit(10)\n'
    (job / "stub_launcher.py").write_text(stub)
    code, out = run(job, "run")
    assert code == 6, out
    packet = (job / "out/w2/packets/A1.md").read_text()
    assert "reader lens 2 failed" in packet
    assert "Ask the user before you start because" in packet


def test_a_failed_writer_is_a_note_not_a_clean_slice(job):
    """B2-4: a writer that failed leaves a note that reaches the final report; zero edits is not 'clean'."""
    config = json.loads((job / "chain.json").read_text())
    (job / "source/b.md").write_text(PAGE)
    config["workflows"].append({"name": "B", "files": ["b.md"]})
    (job / "chain.json").write_text(json.dumps(config))
    stub = STUB.replace('"ok": True', '"ok": p.stem != "B1"') + '\nif stage == "w2": sys.exit(10)\n'
    (job / "stub_launcher.py").write_text(stub)
    code, out = run(job, "run")
    assert code == 6, out
    notes = json.loads((job / "out/w2/edits.json").read_text())["B1"]["notes"]
    assert any("the writer for slice B1 failed" in n for n in notes)
    assert "the writer for slice B1 failed" in (job / "out/final/B-FINAL.md").read_text()


@pytest.mark.parametrize("script", [CHAIN, HERE / "run_oneshot.py"], ids=lambda p: p.name)
def test_no_person_or_home_path_in_the_script(script):
    # Both files: the chain starts run_oneshot.py as its launcher, so that one ships with it.
    text = script.read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:[/\\]Users|/home/|/Users/", text)
    assert not PERSON.search(text)
