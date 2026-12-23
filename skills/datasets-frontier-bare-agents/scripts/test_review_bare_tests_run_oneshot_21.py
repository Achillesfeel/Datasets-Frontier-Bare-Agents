"""Offline tests for run_oneshot.py's refusals at the command line: each one by its own exit code and message.
No agent is started; run with: python -m pytest -q test_review_bare_tests_run_oneshot_21.py
"""
import importlib.util
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


@pytest.fixture(autouse=True)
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


# C272: a bare SystemExit also passes on argparse's own "unrecognized arguments", so each guard is named by its message.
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


# C273: bare.check_model has its own tests; these fail when run_oneshot's main stops asking it.
@pytest.mark.parametrize("model", ["best", "gpt-5", "opusplan", ""])
def test_an_unlisted_model_is_refused_by_main_before_anything_starts(tmp_path, capsys, model):
    code, err = refused(tmp_path, capsys, "--model", model)
    assert code == 2 and "choose a worker model" in err and f"(got {model!r})" in err, err


def test_a_run_with_no_model_is_refused_not_given_a_default(tmp_path, capsys):
    code, err = refused(tmp_path, capsys)
    assert code == 2 and "the following arguments are required: --model" in err, err
