"""Review round 09 of references/wide-waves.md: the guide's rerun, --out and exit 11 lines, and the launcher
behaviour those lines rest on.

No claude call: the probe and run_one are swapped for in-process stand-ins. Run with: python -m pytest <this file>
"""
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
GUIDE = HERE.parent / "references" / "wide-waves.md"
spec = importlib.util.spec_from_file_location("run_tool_worker", HERE / "run_tool_worker.py")
tw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tw)


def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def line_with(start: str) -> str:
    found = [line for line in guide().splitlines() if line.startswith(start)]
    assert len(found) == 1, f"{len(found)} lines start with {start!r}"
    return found[0]


def launch(tmp: Path, dirs: list[str], out: Path, probe, run_one=None):
    """One launcher run with a stand-in probe and worker: (exit code, stderr, rows now in out)."""
    (tmp / "t.md").write_text("Work in {DIR}", encoding="utf-8")
    argv = ["run_tool_worker.py", "--prompt-file", str(tmp / "t.md"), "--dirs", *dirs, "--model", "haiku",
            "--tools", "Read", "--budget-usd", "1", "--jobs", "1", "--pulse-seconds", "0", "--out", str(out)]
    err = io.StringIO()
    with mock.patch.object(tw.shutil, "which", lambda name: "/usr/bin/claude"), \
            mock.patch.object(tw, "probe", probe), mock.patch.object(tw, "run_one", run_one), \
            mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stderr", err):
        try:
            code = tw.main()
        except SystemExit as exc:
            code = exc.code
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    return code, err.getvalue(), rows


def folder(tmp: Path, name: str) -> str:
    (tmp / name).mkdir()
    return str(tmp / name)


def ok_probe(cmd, folder, timeout):
    return {"input_tokens": 6000, "cost_usd": 0}


# C090: with one --out file per launch, "latest row" and "no row" must say which files they are read from.
def test_c090_rerun_rule_names_every_out_file_of_the_wave():
    line = line_with("- Rerun only folders")
    assert "across all of this wave's `--out` files" in line
    assert "no row in any of them" in line
    assert "own file" in line and "keep the earlier files" in line


# C090: the guide's "appends" claim. A reused --out keeps the old ok row beside the newer failure.
def test_c090_launcher_appends_so_an_old_ok_row_stays_beside_a_newer_failure(tmp_path):
    b, out, results = folder(tmp_path, "b"), tmp_path / "live.jsonl", [True, False]

    def run_one(cmd, folder, template, timeout):
        ok = results.pop(0)
        return {"folder": str(folder), "ok": ok, "cost_usd": 0.01, "turns": 1, "report": "done",
                "error": None if ok else "failed"}

    first, _, _ = launch(tmp_path, [b], out, ok_probe, run_one)
    second, _, rows = launch(tmp_path, [b], out, ok_probe, run_one)
    assert (first, second) == (0, 10)
    assert [r["ok"] for r in rows] == [True, False]


# C090, reviewer: the launch examples must follow the one-file-per-launch advice themselves.
def test_c090_each_launch_example_and_the_rerun_name_their_own_out_file():
    examples = re.findall(r'^python .*run_tool_worker\.py.* --out "([^"]+)"$', guide(), re.MULTILINE)
    assert len(examples) == 2 and len(set(examples)) == 2, examples
    rerun = re.search(r"such as `([^`]+)`", line_with("- Rerun only folders")).group(1)
    assert rerun not in examples


# C091, reviewer: after line 78 a failed row is in the file of the launch that wrote it, not always live.jsonl.
def test_c091_failure_lines_point_at_that_launchs_out_file():
    for start in ("- **Exit 10**", "- **Exit 11**"):
        line = line_with(start)
        assert "that launch's `--out` file" in line, line
        assert "live.jsonl" not in line, line


# C091, reviewer: a limit met by the probe exits 11 with no row at all, so the guide must say where to look.
def test_c091_probe_limit_exits_11_with_no_row_and_the_guide_covers_it(tmp_path):
    out = tmp_path / "live.jsonl"

    def limited(cmd, folder, timeout):
        return {"error": "usage limit reached, resets 3pm", "limit_hit": True, "cost_usd": 0}

    code, err, rows = launch(tmp_path, [folder(tmp_path, "b")], out, limited)
    assert code == 11 and rows == []
    assert "no worker started: usage limit reached, resets 3pm" in err
    line = line_with("- **Exit 11**")
    assert "`no worker started`" in line and "no row" in line
    assert "ask the user when" in line   # no reset time printed: the wait is the user's call, not a guess


# C085, reviewer: the user may be unable to plug in, and a value may be null (not measured).
def test_c085_power_line_gives_an_action_when_the_user_cannot_plug_in():
    line = line_with("- In the output, read `battery_saver`")
    assert "If the user cannot" in line and "`low`" in line
    assert "`null`" in line
