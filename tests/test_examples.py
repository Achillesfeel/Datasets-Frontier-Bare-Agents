"""Tests for the shipped examples. Offline."""
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/datasets-frontier-bare-agents/scripts"
SOURCE = SCRIPTS.parent / "examples" / "prepare.py"


def _load_shallow():
    # Run the real source as if installed three folders below the root. Nothing is written there.
    # The unusual folder name keeps any real Prefetch install on this machine out of the result.
    shallow = Path(SCRIPTS.anchor) / "absent-skills" / "datasets-frontier-bare-agents" / "examples" / "prepare.py"
    assert len(shallow.parent.parents) == 3
    ns = {"__name__": "prepare_shallow", "__file__": str(shallow)}
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), ns)
    return ns


def test_shallow_install_asks_for_prefetch(tmp_path, monkeypatch, capsys):
    ns = _load_shallow()  # IndexError from HERE.parents[3] before the fix
    assert ns["PREFETCH"].is_absolute()
    dest = tmp_path / "job"

    monkeypatch.setattr(sys, "argv", ["prepare.py", "paging", str(dest)])
    with pytest.raises(SystemExit) as stop:
        ns["main"]()
    assert stop.value.code == 2
    assert "Give --prefetch the path" in capsys.readouterr().err
    assert not dest.exists()

    monkeypatch.setattr(sys, "argv", ["prepare.py", "--help"])
    with pytest.raises(SystemExit) as stop:
        ns["main"]()
    assert stop.value.code == 0
    assert "--prefetch" in capsys.readouterr().out


NOTICE = SCRIPTS.parent / "examples" / "notice"
DETAILS = (NOTICE / "src" / "brief.md").read_text(encoding="utf-8-sig").split("\n---\n")[-1]
BOM = b"\xef\xbb\xbf"


def load(path):
    spec = importlib.util.spec_from_file_location("notice_check_c044", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("bare,prefetch", [
    ("datasets-frontier-bare-agents/2.8.13", "datasets-frontier-prefetch/1.15.4"),
    ("datasets-frontier-bare-agents/2.8.12", "datasets-frontier-prefetch/1.15.3"),
    ("datasets-frontier-bare-agents/2.8.11", "datasets-frontier-prefetch/1.15.2"),
    ("datasets-frontier-bare-agents/2.8.10", "datasets-frontier-prefetch/1.15.1"),
    ("datasets-frontier-bare-agents/2.8.9", "datasets-frontier-prefetch/1.15.0"),
    ("datasets-frontier-bare-agents/2.8.7", "datasets-frontier-prefetch/1.13.2"),
    ("bare-agents", "prefetch"),
    ("Datasets-Frontier-Bare-Agents", "Datasets-Frontier-Prefetch"),
])
def test_prefetch_discovery_uses_paired_install_or_sibling(monkeypatch, bare, prefetch):
    prepare = load(SOURCE)
    root = Path("plugins")
    prepare.HERE = root / bare / "skills/datasets-frontier-bare-agents/examples"
    script = Path("skills/datasets-frontier-prefetch/scripts/job_packet.py")
    expected = root / prefetch / script
    unrelated = root / "datasets-frontier-prefetch/9.9.9" / script
    monkeypatch.setattr(Path, "is_file", lambda path: path in {expected, unrelated})
    assert prepare.neighbouring_prefetch() == expected
    monkeypatch.setattr(Path, "is_file", lambda path: path == unrelated)
    assert not prepare.neighbouring_prefetch().is_file()


def test_combined_checkout_prefers_its_own_prefetch(monkeypatch):
    prepare = load(SOURCE)
    root = Path("checkout/plugins")
    skill = Path("skills/datasets-frontier-bare-agents/examples")
    script = Path("skills/datasets-frontier-prefetch/scripts/job_packet.py")
    combined = root / "prefetch" / script
    legacy = root / "Datasets-Frontier-Prefetch" / script
    monkeypatch.setattr(Path, "is_file", lambda path: path in {legacy, combined})
    prepare.HERE = root / "bare-agents" / skill
    assert prepare.neighbouring_prefetch() == combined
    prepare.HERE = root / "Datasets-Frontier-Bare-Agents" / skill
    assert prepare.neighbouring_prefetch() == legacy


def test_missing_explicit_prefetch_does_not_fall_back(monkeypatch, capsys):
    prepare = load(SOURCE)
    prepare.PREFETCH = SOURCE
    monkeypatch.setattr(sys, "argv", ["prepare.py", "paging", "job", "--prefetch", "absent"])
    monkeypatch.setattr(Path, "is_file", lambda path: path == SOURCE)
    monkeypatch.setattr(Path, "mkdir", lambda *a, **kw: pytest.fail("must not create a job"))
    with pytest.raises(SystemExit) as stop:
        prepare.main()
    assert stop.value.code == 2
    assert "Give --prefetch the path" in capsys.readouterr().err


def run(module, tmp_path, monkeypatch, hook, bom):
    body = (hook + "\n" + DETAILS).encode("utf-8")
    (tmp_path / "notice.txt").write_bytes((BOM if bom else b"") + body)
    monkeypatch.chdir(tmp_path)
    module.check()


def test_bom_on_notice_is_rejected_as_bad_punctuation(tmp_path, monkeypatch, capsys):
    # Notepad and PowerShell Out-File add the mark; the hook itself is valid.
    module = load(NOTICE / "check.py")
    run(module, tmp_path, monkeypatch, "Got a book to swap?", bom=False)  # Control: the fixture passes unmarked.
    run(module, tmp_path, monkeypatch, "Got a book to swap?", bom=True)
    assert "match the brief" in capsys.readouterr().out


def test_bom_does_not_hide_a_hook_that_breaks_the_rule(tmp_path, monkeypatch):
    module = load(NOTICE / "check.py")
    with pytest.raises(SystemExit, match="without links or numbers"):
        run(module, tmp_path, monkeypatch, "Got 2 books to swap?", bom=True)


def test_bom_on_a_brief_without_divider_breaks_the_approved_lines(tmp_path, monkeypatch):
    # With no divider the whole brief is the approved lines, so the mark lands in the first of them.
    home = tmp_path / "copy"
    (home / "src").mkdir(parents=True)
    shutil.copyfile(NOTICE / "check.py", home / "check.py")
    (home / "src" / "brief.md").write_bytes(BOM + DETAILS.encode("utf-8"))
    module = load(home / "check.py")
    work = tmp_path / "work"
    work.mkdir()
    run(module, work, monkeypatch, "Got a book to swap?", bom=False)


EXAMPLES = SCRIPTS.parent / "examples"


def _copy(tmp_path):
    """Give the test its own examples folder so a template file can go missing."""
    examples = tmp_path / "kit" / "examples"
    examples.mkdir(parents=True)
    shutil.copyfile(EXAMPLES / "prepare.py", examples / "prepare.py")
    shutil.copytree(EXAMPLES / "paging", examples / "paging")
    prefetch = tmp_path / "job_packet.py"
    prefetch.write_text("", encoding="utf-8")
    return examples, prefetch


def _run(examples, prefetch, dest, *more, encoding=None):
    env = dict(os.environ)
    env.pop("PYTHONUTF8", None)
    if encoding:
        env["PYTHONIOENCODING"] = encoding
    return subprocess.run(
        [sys.executable, "-B", str(examples / "prepare.py"), "paging", str(dest),
         "--prefetch", str(prefetch), *more],
        capture_output=True, env=env, timeout=60)


def test_failed_first_run_leaves_no_folder_to_block_the_rerun(tmp_path):
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "job"
    hidden = tmp_path / "check.py.away"
    (examples / "paging" / "check.py").rename(hidden)  # Copied after src/, so src/ is already there.
    first = _run(examples, prefetch, dest)
    assert first.returncode != 0
    assert b"FileNotFoundError" in first.stderr  # The cause still reaches the user.
    hidden.rename(examples / "paging" / "check.py")
    second = _run(examples, prefetch, dest)
    assert not (first.returncode and second.returncode), second.stderr.decode(errors="replace")
    assert (dest / "JOB.json").is_file()
    assert (dest / "src" / "pages.py").is_file()


def test_refusal_keeps_a_folder_that_was_already_there(tmp_path):
    # Guard on the fix: the cleanup must never reach a folder this run did not make.
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "job"
    dest.mkdir()
    (dest / "mine.txt").write_text("keep", encoding="utf-8")
    done = _run(examples, prefetch, dest)
    assert done.returncode == 2
    assert b"Choose a new directory" in done.stderr
    assert (dest / "mine.txt").read_text(encoding="utf-8") == "keep"


def test_path_outside_the_stdout_code_page_still_exits_zero(tmp_path):
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "\u0440\u0430\u0431\u043e\u0442\u0430"  # Cyrillic: not in cp1252.
    done = _run(examples, prefetch, dest, encoding="cp1252:strict")
    assert (dest / "JOB.json").is_file()  # The job was complete before the print.
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert b"UnicodeEncodeError" not in done.stderr
    assert done.stdout.decode("cp1252").strip() == str(dest / "JOB.json").encode(
        "cp1252", "backslashreplace").decode("cp1252")


def test_encodable_path_prints_unchanged(tmp_path):
    # Guard on the fix: a name the code page holds must come out as before.
    examples, prefetch = _copy(tmp_path)
    dest = tmp_path / "caf\u00e9"
    done = _run(examples, prefetch, dest, encoding="cp1252:strict")
    assert done.returncode == 0, done.stderr.decode(errors="replace")
    assert done.stdout.decode("cp1252").strip() == str(dest / "JOB.json")
