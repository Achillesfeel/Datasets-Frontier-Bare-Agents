from types import SimpleNamespace

import workflow


def test_f098_body_lines_are_not_headings(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow, "snapshot", lambda job: ({}, ""))
    count = 0

    def warnings_for(goal="## Goal", hold="## Must hold", keep="## Keep"):
        nonlocal count
        count += 1
        text = f"{goal}\nIt works.\n\n{hold}\n- Adds numbers\n\n{keep}\n- Old names"
        monkeypatch.setattr(workflow.Run, "ask", lambda self, wave, payloads: {"draft": text})
        run = workflow.Run(SimpleNamespace(output=tmp_path / str(count), context=""), 1)
        assert run.draft()[0] == 0
        return run.warnings

    # Real headings stay accepted, with trailing text, punctuation or other markup.
    assert warnings_for() == []
    for goal in (
        "## Goal (what the user sees)",
        "## Goal.",
        "> ## Goal",
        "- **Goal**: it works",
        "**Goal:** it works",
        "**Goal** - it works",
        "**Goal (what the user sees)**",
        "**Goal**",
        "Goal:",
        "Goal\n====",
    ):
        assert warnings_for(goal=goal) == [], goal
    assert warnings_for(hold="## Must hold - behaviours") == []
    assert warnings_for(hold="**Must hold:**") == []
    assert warnings_for(keep="## Keep?") == []

    # A bullet or sentence that only starts with the word is not a heading.
    for keep in (
        "- Keep the old return value?",
        "* Keep the old return value?",
        "- Keep: the old return value?",
        "* Keep: the old return value?",
        "Keep: the old return value?",
        "- **Keep** the old return value?",
        "- **Keep the old return value?**",
    ):
        assert warnings_for(keep=keep) == ["missing headings: Keep"], keep
    for goal in ("Goal of this change is speed.", "Goal: speed of this change"):
        assert warnings_for(goal=goal) == ["missing headings: Goal"], goal
