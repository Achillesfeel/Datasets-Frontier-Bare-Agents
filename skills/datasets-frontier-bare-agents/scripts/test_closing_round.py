"""The last round: one batch at a time in an answers folder, quotes that point at something, and names that differ by case."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bare  # noqa: E402
import run_oneshot as ro  # noqa: E402
import synthesis_check as sc  # noqa: E402
import workflow  # noqa: E402


def batch(tmp_path, monkeypatch, probe=None):
    (tmp_path / "a.md").write_text("the packet", encoding="utf-8")
    (tmp_path / "steps.md").write_text("do it", encoding="utf-8")
    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "load_check", probe or (lambda *a: 12))
    return ro.main(["--prompt-file", str(tmp_path / "steps.md"), "--packet", str(tmp_path / "a.md"), "--model", "haiku", "--budget-usd", "0.1"])


def test_a_second_batch_into_the_same_folder_is_refused_before_it_spends(tmp_path, monkeypatch, capsys):
    seen = []

    def probe(*_):                                             # the first batch is at its paid load check
        seen.append(batch(tmp_path, monkeypatch, lambda *a: pytest.fail("the second batch spent")))
        return 12
    assert batch(tmp_path, monkeypatch, probe) == 12
    assert seen == [5]
    assert "another run is using" in capsys.readouterr().err


def test_the_folder_is_free_again_afterwards(tmp_path, monkeypatch):
    assert batch(tmp_path, monkeypatch) == batch(tmp_path, monkeypatch) == 12


def test_a_killed_batch_leaves_nothing_that_blocks_the_next(tmp_path, monkeypatch):
    code = f"import sys,os; sys.path.insert(0,{str(Path(ro.__file__).parent)!r}); import bare\nwith bare.only_run({str(tmp_path / 'answers')!r}) as mine:\n assert mine; os._exit(9)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 9
    assert batch(tmp_path, monkeypatch) == 12


def test_the_lock_is_never_sent_as_a_packet(tmp_path):
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    with bare.only_run(tmp_path / "answers"):
        pass
    assert [p.name for p in ro.packet_list(None, str(tmp_path), "**/*")] == ["a.md"]


def reply(quote):
    return {"status": "clear", "input": 1, "expected": 2, "observed": 2, "file": "a.py", "line": 1, "quote": quote, "reason": "traced"}


@pytest.mark.parametrize("quote", ["e", " ", ")", "return", "tot"])
def test_a_scrap_of_a_line_is_not_a_citation(quote):
    with pytest.raises(ValueError, match="citation|incomplete"):
        workflow.evidence(reply(quote), {"a.py": b"    return total(e)\n"})


@pytest.mark.parametrize("line, quote", [("    return total(e)", "return total(e)"), ("    return total(e)", "total(e)"), ("  }", "}"), ("ok", "ok")])
def test_a_whole_line_or_a_real_part_of_one_is_a_citation(line, quote):
    assert workflow.evidence(reply(quote), {"a.py": (line + "\n").encode()}) is True


def rows(path):
    return [{"id": 1, "path": "README.md", "line": 3, "says": "5"}], [{"claim": "It is 5", "row": 1, "path": path, "line": 3, "says": "5"}]


def test_names_that_differ_only_by_case_are_pointed_out():
    found = sc.check(*rows("readme.md"))
    assert len(found) == 1 and found[0].startswith("CASE DIFFERS")


def test_a_windows_path_has_no_case():
    finder, claim = rows("C:/Work/README.md")
    finder[0]["path"] = "c:/work/readme.md"
    assert sc.check(finder, claim) == []


def test_another_way_to_write_the_same_path_is_still_the_same():
    assert sc.check(*rows(".\\README.md")) == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
