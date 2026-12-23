"""X030: one packet file under two spellings is a duplicate; hard links are not; a non-regular path is named as such."""
import importlib.util
import os
import sys
from pathlib import Path, PurePosixPath

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def refuser(tmp_path, monkeypatch, capsys):
    """Return refusal(*packets): what packet_inputs writes when it refuses them, or "" when it accepts them."""
    steps = tmp_path / "steps.md"
    steps.write_text("Summarise the packet.\n", encoding="utf-8")

    def refusal(*paths):
        argv = ["--prompt-file", str(steps), "--model", "haiku", "--jobs", "2", "--budget-usd", "0.5"]
        for path in paths:
            argv += ["--packet", str(path)]
        ap, a, _ = ro.arguments(argv)
        try:
            ro.packet_inputs(ap, a)
        except SystemExit as exc:
            assert exc.code == 2
            return capsys.readouterr().err
        return ""

    # macOS: resolve() keeps the letter case as typed, and paths compare case-sensitively (Windows paths do not).
    monkeypatch.setattr(Path, "resolve",
                        lambda self, strict=False: PurePosixPath(os.path.abspath(self).replace(os.sep, "/")))
    return refusal


def test_x030_one_file_under_two_spellings_is_a_duplicate(tmp_path, monkeypatch, capsys):
    first, second = tmp_path / "Pack.md", tmp_path / "pack.md"
    first.write_text("packet body\n", encoding="utf-8")
    if not second.is_file():   # only this check needs such a disk; the ones below run everywhere
        pytest.skip("needs a case-insensitive file system, as on macOS or Windows")
    assert "duplicate packet path" in refuser(tmp_path, monkeypatch, capsys)(first, second)


def test_x030_hard_links_are_two_packets_and_a_directory_is_named_as_such(tmp_path, monkeypatch, capsys):
    refusal = refuser(tmp_path, monkeypatch, capsys)
    # Two hard links are two directory entries: still accepted, even when the names differ only by case.
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    link_a, link_b = tmp_path / "one" / "a.md", tmp_path / "two" / "A.md"
    link_a.write_text("linked body\n", encoding="utf-8")
    os.link(link_a, link_b)
    assert refusal(link_a, link_b) == ""

    # A directory takes the same branch as a pipe: it exists but is not a regular file.
    err = refusal(tmp_path / "one")
    assert "not a regular file" in err and "no such packet" not in err
    assert "no such packet" in refusal(tmp_path / "absent.md")
