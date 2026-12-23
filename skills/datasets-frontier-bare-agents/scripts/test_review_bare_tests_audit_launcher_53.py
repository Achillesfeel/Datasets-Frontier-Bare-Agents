"""Offline tests added with review items C213, C214 and C218: cases the audited tests left out. No claude call.

Run with: python -m pytest -q test_review_bare_tests_audit_launcher_53.py
"""
import sys

from test_audit_launcher import ro, run_doer
from test_calibrate import cal

# Stands in for claude in a one-shot probe: one result event whose start load is nearly all cache tokens.
CACHED_ONESHOT = r"""
import json
usage = {"input_tokens": 4, "cache_read_input_tokens": 3000, "cache_creation_input_tokens": 40000}
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "OK", "usage": usage,
                  "total_cost_usd": 0.01}))
"""


def test_c213_probe_stopped_by_a_usage_limit_exits_11(monkeypatch, capsys, tmp_path):
    # Exit 11 tells the caller to wait and rerun; 12 for a limit would make it give the wave up.
    code, rows, err = run_doer(monkeypatch, capsys, tmp_path, "limit")
    assert code == 11 and rows == [] and "usage limit" in err, err


def test_c214_oneshot_load_check_counts_cached_tokens(monkeypatch, capsys, tmp_path):
    # 4 + 3,000 + 40,000 = 43,004 through run_oneshot's own probe: input_tokens alone would pass the 3,000 limit.
    (tmp_path / "p.md").write_text("packet", encoding="utf-8")
    (tmp_path / "steps.md").write_text("Read it.", encoding="utf-8")
    started = []
    monkeypatch.setattr(ro.shutil, "which", lambda name: "/usr/bin/claude")
    monkeypatch.setattr(ro, "oneshot_cmd", lambda *a, **k: [sys.executable, "-c", CACHED_ONESHOT])
    monkeypatch.setattr(ro, "run_one", lambda *a, **k: started.append(a) or
                        {"ok": True, "seconds": 0, "input_tokens": 3000, "output_tokens": 1, "cost_usd": 0})
    code = ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "p.md"), "--model", "haiku",
                    "--budget-usd", "0.1"])
    err = capsys.readouterr().err
    assert code == 12 and started == [] and "43004" in err, err


def test_c218_one_agent_is_left_when_free_memory_is_nearly_gone():
    # (2100 - 2000) / 300 rounds down to 0 agents; a setting of 0 is refused as --jobs.
    got, notes = cal.settings(16, 2_100, 0.6, False, "no_tools")
    assert got == {"low": 1, "middle": 1, "upper": 1}
    assert any("Free memory (2100 MB) is below" in n for n in notes)
    assert cal.settings(16, 500, 0.6, False)[0] == {"low": 1, "middle": 1, "upper": 1}      # less free than the spare


def test_c218_one_agent_is_left_when_battery_saver_halves_a_tiny_machine():
    assert cal.settings(1, 8_000, 0.9, True)[0] == {"low": 1, "middle": 1, "upper": 1}       # 1 // 2 is 0
    assert cal.settings(1, 8_000, 0.2, False)[0] == {"low": 1, "middle": 1, "upper": 1}      # throttled
    assert cal.settings(1, 8_000, 0.9, True, "no_tools")[0] == {"low": 1, "middle": 1, "upper": 1}
