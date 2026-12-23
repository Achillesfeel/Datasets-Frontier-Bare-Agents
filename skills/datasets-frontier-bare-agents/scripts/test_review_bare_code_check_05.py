"""C044: the notice example's check must read a BOM-marked file the way workflow.py does."""
import importlib.util
import shutil
from pathlib import Path

import pytest

NOTICE = Path(__file__).resolve().parents[1] / "examples" / "notice"
DETAILS = (NOTICE / "src" / "brief.md").read_text(encoding="utf-8-sig").split("\n---\n")[-1]
BOM = b"\xef\xbb\xbf"


def load(path):
    spec = importlib.util.spec_from_file_location("notice_check_c044", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(module, tmp_path, monkeypatch, hook, bom):
    body = (hook + "\n" + DETAILS).encode("utf-8")
    (tmp_path / "notice.txt").write_bytes((BOM if bom else b"") + body)
    monkeypatch.chdir(tmp_path)
    module.check()


def test_reveals_bug_bom_on_notice_is_rejected_as_bad_punctuation(tmp_path, monkeypatch, capsys):
    # Notepad and PowerShell Out-File add the mark; the hook itself is valid.
    module = load(NOTICE / "check.py")
    run(module, tmp_path, monkeypatch, "Got a book to swap?", bom=False)  # Control: the fixture passes unmarked.
    print("PROOF_REACHED", flush=True)
    run(module, tmp_path, monkeypatch, "Got a book to swap?", bom=True)
    assert "match the brief" in capsys.readouterr().out


def test_bom_does_not_hide_a_hook_that_breaks_the_rule(tmp_path, monkeypatch):
    module = load(NOTICE / "check.py")
    with pytest.raises(SystemExit, match="without links or numbers"):
        run(module, tmp_path, monkeypatch, "Got 2 books to swap?", bom=True)


def test_reveals_bug_bom_on_a_brief_without_divider_breaks_the_approved_lines(tmp_path, monkeypatch):
    # With no divider the whole brief is the approved lines, so the mark lands in the first of them.
    home = tmp_path / "copy"
    (home / "src").mkdir(parents=True)
    shutil.copyfile(NOTICE / "check.py", home / "check.py")
    (home / "src" / "brief.md").write_bytes(BOM + DETAILS.encode("utf-8"))
    module = load(home / "check.py")
    work = tmp_path / "work"
    work.mkdir()
    print("PROOF_REACHED", flush=True)
    run(module, work, monkeypatch, "Got a book to swap?", bom=False)
