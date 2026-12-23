"""Review slice bare-code-workflow-24: one test per item fixed in workflow.py.

No model call and no paid program. C306 starts this Python once to run a generated check.
C307 is a guard for behaviour that was already right. C316 is structural: it moved code and changed no behaviour.
"""

import inspect
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402


def make_job(tmp_path, monkeypatch, files, **extra):
    root = tmp_path / "src"
    for name in files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "pack.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(workflow.bare, "check_model", lambda model: None)
    cfg = dict(
        root="src",
        files=files,
        output="out",
        request="tidy",
        prefetch="pack.py",
        check=[sys.executable, "-c", "pass"],
        recipe="quick",
        model="m",
        budget_usd=0.1,
        jobs=1,
    )
    path = tmp_path / "job.json"
    path.write_text(json.dumps(cfg | extra), encoding="utf-8")
    return workflow.Job(path, None)


def test_c306_generated_check_loads_files_under_dotted_folders(tmp_path):
    files = [".github/scripts/c306a.py", "v1.2/c306b.py", "c306pkg/c306c.py"]
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True)
        (tmp_path / name).write_text("VALUE = 1\n", encoding="utf-8")
    check = (
        "def check(m):\n"
        '    assert m["c306a"].VALUE == 1 and m["c306b"].VALUE == 1, "both dotted folders load"\n'
        '    import c306pkg.c306c\n'
        '    assert m["c306c"] is c306pkg.c306c, "a real package still loads under its parent"\n'
    )
    script = workflow.LOADER.replace("@FILES@", ascii(files)) + check + workflow.CALL
    (tmp_path / "CHECK.py").write_text(script, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "CHECK.py"],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr


def test_c307_function_form_refuses_two_files_with_one_module_name(tmp_path, monkeypatch):
    # Guard only: the job is refused before the loader could key two files alike.
    with pytest.raises(ValueError, match="cannot tell apart two files with the same module name"):
        make_job(tmp_path, monkeypatch, ["a/utils.py", "b/utils.py"], check_form="function")


@pytest.mark.parametrize(
    "tail",
    [
        b"Traceback (most recent call last):\nValueError: WITNESS: MATCH\n",
        b"NOT A WITNESS: MATCH\n",
        b"WITNESS:\nMATCH\n",
    ],
)
def test_c310_only_a_whole_last_line_is_a_witness_match(tmp_path, tail):
    log = tmp_path / "check.log"
    log.write_bytes(tail)
    assert workflow.witnessed(1, log) == "no match line"


def test_c310_a_real_match_line_still_counts(tmp_path):
    log = tmp_path / "check.log"
    for tail in (b"WITNESS: MATCH", b"tracing\r\nWITNESS: MATCH\r\n", b"x\n  WITNESS: MATCH  \n\n"):
        log.write_bytes(tail)
        assert workflow.witnessed(1, log) == 1
    assert workflow.witnessed(0, log) == 0


def test_c312_longer_closing_fence_and_trailing_space_are_stripped():
    body = "def check(m):\n    assert m"
    assert workflow.unfence("```python\n" + body + "\n````") == (body, True)
    assert workflow.unfence("~~~\n" + body + "\n~~~~~") == (body, True)
    assert workflow.unfence("```python\n" + body + "\n```\n") == (body, True)
    assert workflow.unfence("```python\n" + body + "\n``` \n\n") == (body, True)
    # A closing fence shorter than the opening one closes nothing.
    short = "````\n" + body + "\n```"
    assert workflow.unfence(short) == (short, False)
    assert workflow.unfence(body) == (body, False)


def test_c313_integer_too_large_for_a_float_is_refused_as_an_amount():
    with pytest.raises(ValueError, match="expected a positive USD amount"):
        workflow.money(10**400)
    assert workflow.money(3) == 3


def test_c315_guess_lines_end_only_at_lf():
    for sep in ("\u2028", "\u2029", "\x85", "\x0c", "\r"):
        text = f"Is the limit 50?{sep}Yes, confirmed by ops\nKeep the old name?\n"
        assert workflow.guess_lines(text) == ["Keep the old name?"], repr(sep)
    assert workflow.guess_lines("a\nb?\r\nc") == ["b?"]


def test_c316_wave_planning_is_its_own_method(tmp_path, monkeypatch):
    # Structural: the constructor validates keys, _plan_waves builds the waves.
    assert "params[" not in inspect.getsource(workflow.Job.__init__)
    assert "params[" in inspect.getsource(workflow.Job._plan_waves)
    job = make_job(tmp_path, monkeypatch, ["a.py"], recipe="contest", adversarial=True)
    assert list(job.waves) == [
        "read",
        "write",
        "review",
        "challenge",
        "adjudicate",
        "repair",
        "recheck",
        "rechallenge",
        "readjudicate",
        "contest",
    ]
    assert list(job.waves["write"]) == ["w1", "w2"] and job.ladder == [] and job.challenge is True


def test_c318_check_timeout_over_one_day_is_refused_before_any_spend(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="check_timeout needs positive integer seconds, at most 86400"):
        make_job(tmp_path, monkeypatch, ["a.py"], check_timeout=9999999)


def test_c318_one_day_is_still_allowed(tmp_path, monkeypatch):
    assert make_job(tmp_path, monkeypatch, ["a.py"], check_timeout=86400).timeout == 86400


def test_c320_prompt_spells_editable_paths_as_the_files_are_named():
    job = SimpleNamespace(request="tidy", brief=None, unconfirmed=0, editable=["donn\u00e9es.py"])
    text = workflow.prompt(job, "write")
    assert 'Editable paths: ["donn\u00e9es.py"]' in text
    assert "\\u00e9" not in text


def reply_citing(line, quote):
    return dict(
        status="clear", input=1, expected=1, observed=1, file="a.py", line=line, quote=quote, reason="traced"
    )


@pytest.mark.parametrize("sep", ["\x0c", "\x0b", "\r", "\x1c", "\x85", "\u2028", "\u2029"])
def test_c321_citation_lines_are_counted_at_lf_only(sep):
    files = {"a.py": f"# page{sep}break\r\ntotal = 1\r\nreturn total\n".encode()}
    assert workflow.evidence(reply_citing(3, "return total"), files) is True
    with pytest.raises(ValueError, match="challenge citation does not match"):
        workflow.evidence(reply_citing(4, "return total"), files)


def test_c321_challenge_packet_numbers_lines_as_the_citation_check_does(tmp_path):
    copies = {"w1": {"a.py": b"\xef\xbb\xbf# page\x0cbreak\r\ntotal = 1\r\n\r\nreturn total\n"}}
    sent = {}

    def ask(wave, data):
        sent[wave] = data
        return {}

    run = SimpleNamespace(copies=copies, ask=ask, candidates={}, job=SimpleNamespace(witness=None))
    workflow.Run.challenge(run, ["w1"], False)
    lines = sent["challenge"]["w1"]["proposed_files"]["a.py"]
    # CRLF leaves no CR behind, and the last LF opens no extra line.
    assert lines == ["# page\x0cbreak", "total = 1", "", "return total"]
    assert workflow.evidence(reply_citing(lines.index("return total") + 1, "return total"), copies["w1"]) is True
    # --reuse rebuilds the files from the stored packet and must number them alike.
    rebuilt = {"a.py": "\n".join(lines).encode()}
    assert workflow.evidence(reply_citing(4, "return total"), rebuilt) is True
