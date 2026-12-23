"""Offline checks for strict response parsing, accounting and worker discovery."""
import json
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

import workflow
import run_oneshot
import run_tool_worker


def test_unambiguous_answer():
    assert run_oneshot.parse_answer('{"a":1}', []) == {"a": 1}
    for raw in ['{"a":1,"a":2}', '{"a":1e999}', '{"a":NaN}', '~~~\n{"a":1}']:
        assert run_oneshot.parse_answer(raw, []) is None


def test_receipt_duplicate_stops_and_reserves(tmp_path):
    run = workflow.Run(SimpleNamespace(output=tmp_path), Decimal("10"))
    folder = tmp_path / "write/1/answers"
    folder.mkdir(parents=True)
    row = json.dumps({"ok": True, "cost_usd": .13, "packet": "writer.md"})
    (folder / "results.jsonl").write_text((row + "\n") * 2)
    (folder / "probes.jsonl").write_text('{"ok":true,"cost_usd":0.01}')
    with pytest.raises(ValueError, match="receipt"):
        run.account("write", 1, ["writer"], "example", Decimal("1"), 0)
    assert run.spent == Decimal(".14")
    assert run.reserved == Decimal(".13")


def test_per_folder_discovery_and_failure(monkeypatch, tmp_path):
    dirs = [tmp_path / n for n in ("one", "two", "three")]
    monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: ["keep", d.name])
    assert run_tool_worker.discover_hidden([], dirs, ["keep"], 2) == [["one"], ["two"], ["three"]]
    with pytest.raises(ValueError, match="not found"):
        run_tool_worker.discover_hidden([], dirs, ["absent"], 2)


def _claude_folder(folder):
    skill = folder / ".claude/skills/keep"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("keep")
    (folder / ".claude/settings.json").write_text('{"skillOverrides": {"old": "off"}}')
    return folder


def _discovered(monkeypatch, dirs, twins=None):
    """The folders whose own list was read, with every folder's result checked against its own list, or against
    the list of the folder `twins` names for it."""
    seen = []
    monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: seen.append(d) or ["keep", d.name])
    hidden = run_tool_worker.discover_hidden([], dirs, ["keep"], 1)
    assert hidden == [[name] for name in twins or [d.name for d in dirs]]
    return seen


def test_equal_folders_share_a_list_and_its_failure(monkeypatch, tmp_path):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two", "three")]
    assert _discovered(monkeypatch, dirs, ["one", "one", "one"]) == dirs[:1]
    with pytest.raises(ValueError, match="not found"):   # the named skill is on disk but Claude Code does not list it
        monkeypatch.setattr(run_tool_worker, "listed_skills", lambda cmd, d: ["other"])
        run_tool_worker.discover_hidden([], dirs, ["keep"], 1)


@pytest.mark.parametrize("path, text", [
    (".claude/skills/own/SKILL.md", "own"),                      # one more skill
    (".claude/skills/keep/SKILL.md", "name: other"),             # the same skill name with other content
    (".claude/commands/own.md", "own"),                          # commands are listed with the skills
    (".claude/settings.json", '{"skillOverrides": {}}'),         # other overrides
    (".git", "gitdir: elsewhere"),                               # its own repository, so another search upwards
])
def test_a_folder_that_differs_gets_its_own_list(monkeypatch, tmp_path, path, text):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two", "three")]
    (dirs[1] / path).parent.mkdir(parents=True, exist_ok=True)
    (dirs[1] / path).write_text(text)
    assert _discovered(monkeypatch, dirs, ["one", "two", "one"]) == dirs[:2]


@pytest.mark.parametrize("path, text", [
    (".claude/settings.json", '{"enabledPlugins": {"a@b": true}}'),   # plugins can be installed for one path only
    (".claude/settings.json", "not json"),
    (".git", "gitdir: elsewhere"),
])
def test_equal_folders_with_a_path_bound_part_are_not_grouped(monkeypatch, tmp_path, path, text):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two")]
    for folder in dirs:
        (folder / path).write_text(text)
    assert _discovered(monkeypatch, dirs) == dirs


@pytest.mark.parametrize("name", ["Settings.json", "SETTINGS.LOCAL.JSON"])
def test_settings_in_another_case_are_still_settings(monkeypatch, tmp_path, name):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two")]
    for folder in dirs:
        (folder / ".claude/settings.json").unlink()
        (folder / ".claude" / name).write_text('{"enabledPlugins": {"a@b": true}}')
    if (dirs[0] / ".claude" / name.lower()).exists():   # Windows and macOS open this file as settings.json, so its plugins count
        assert _discovered(monkeypatch, dirs) == dirs
    else:   # Linux: Claude Code never opens it, so it is a file like any other and equal folders share one list
        assert _discovered(monkeypatch, dirs, ["one", "one"]) == dirs[:1]


def test_equal_folders_under_other_parents_are_not_grouped(monkeypatch, tmp_path):
    dirs = [_claude_folder(tmp_path / n) for n in ("a/one", "b/one")]
    assert _discovered(monkeypatch, dirs) == dirs


def test_a_linked_skill_is_not_grouped(monkeypatch, tmp_path):
    dirs = [_claude_folder(tmp_path / n) for n in ("one", "two")]
    (tmp_path / "far").mkdir()
    for folder in dirs:
        link = folder / ".claude/skills/far"
        if os.name == "nt":   # a junction needs no privilege, and Python does not call it a symlink
            import _winapi
            _winapi.CreateJunction(str(tmp_path / "far"), str(link))
        else:
            link.symlink_to(tmp_path / "far", target_is_directory=True)
    assert _discovered(monkeypatch, dirs) == dirs
