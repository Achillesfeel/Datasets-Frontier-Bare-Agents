import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402

GUESSES = ["Totals round up?", "**Negative input raises?**", "Output stays sorted\uff1f"]
GUESSED = "## Goal\n{}\n## Must hold\nZero stays zero.\n{}\n## Keep\n{}".format(*GUESSES)
SETTLED = "## Goal\nTotals round up.\n## Must hold\nZero stays zero.\n## Keep\nOutput stays sorted."


def make_job(base, brief, **extra):
    (base / "src").mkdir(parents=True)
    (base / "src" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (base / "tool.py").write_text("", encoding="utf-8")
    (base / "BRIEF.md").write_text(brief, encoding="utf-8")
    cfg = dict(
        root="src",
        files=["a.py"],
        output="out",
        request="Fix the rounding",
        prefetch="tool.py",
        recipe="quick",
        model="haiku",
        budget_usd=0.1,
        jobs=1,
        brief_file="BRIEF.md",
    )
    (base / "job.json").write_text(json.dumps(cfg | extra), encoding="utf-8")
    return workflow.Job(base / "job.json", base / "tool.py", "check")


def test_h052_unconfirmed_lines_not_called_confirmed(tmp_path, monkeypatch):
    monkeypatch.setattr(workflow.bare, "check_model", lambda *args: None)
    base = tmp_path.resolve()
    for form, extra in (("function", {}), ("script", {"check_form": "script"})):
        job = make_job(base / form, GUESSED, allow_unconfirmed_brief=True, **extra)
        assert (job.check_form, job.unconfirmed) == (form, 3)
        for role in ("read", "write", "repair", "review", "check"):
            text = workflow.prompt(job, role)
            assert "confirmed by the user" not in text, (form, role)
            assert "confirmed brief" not in text, (form, role)
            assert "every Must hold line" not in text, (form, role)
            assert "NOT confirmed" in text and "not requirements" in text
            assert json.dumps(GUESSES, ensure_ascii=False) in text
            assert GUESSED in text
        check = workflow.prompt(job, "check")
        assert "every confirmed Must hold line" in check
        assert "at least two confirmed Keep behaviours" in check
        settled = make_job(base / (form + "-settled"), SETTLED, **extra)
        text = workflow.prompt(settled, "check")
        assert settled.unconfirmed == 0
        assert "Targeted brief, confirmed by the user:" in text
        assert "confirmed brief" in text and "every Must hold line" in text
        assert "NOT confirmed" not in text
