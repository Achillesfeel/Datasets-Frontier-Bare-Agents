"""Every link in the guides leads somewhere: the file exists, and so does the heading."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = [p for p in ROOT.rglob("*.md") if not {".git", "evals", "tests"} & set(p.relative_to(ROOT).parts)]
# [x](path "title"), [x](<path>), src="path", href="path", srcset="path" and [x]: path
LINK = re.compile(r"""\]\(<([^>]+)>|\]\(([^)\s<]+)|\b(?:src|href|srcset)="([^"]+)"|^\[[^\]]+\]:\s+(\S+)""", re.M)


def anchors(page):
    """The anchors GitHub gives a page's headings. A heading used twice gets -1, -2 and so on."""
    found, seen = set(), {}
    for title in re.findall(r"^#+ (.+)$", re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S), re.M):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title)
        slug = re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-")
        seen[slug] = seen.get(slug, -1) + 1
        found.add(f"{slug}-{seen[slug]}" if seen[slug] else slug)
    return found


def broken(page):
    text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S)
    for link in LINK.findall(text):
        link = next(part for part in link if part).split(",")[0].split()[0]          # a srcset holds "file size, file size"
        if re.match(r"https?:|mailto:|data:", link):
            continue
        path, _, anchor = link.partition("#")
        target = (page.parent / path).resolve() if path else page
        if not target.exists():
            yield f"{page.relative_to(ROOT).as_posix()}: {link}: no such file"
        elif anchor and target.suffix == ".md" and anchor not in anchors(target):
            yield f"{page.relative_to(ROOT).as_posix()}: {link}: no such heading"


def test_every_link_in_the_guides_leads_somewhere():
    assert len(PAGES) > 5
    assert [b for page in PAGES for b in broken(page)] == []


def test_local_links_stay_with_the_plugin_or_copied_skill():
    skill = ROOT / "skills/datasets-frontier-bare-agents"
    for page in PAGES:
        boundary = skill if page.is_relative_to(skill) else ROOT
        text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S)
        for link in LINK.findall(text):
            target = next(part for part in link if part).split("#")[0]
            if target and not re.match(r"https?:|mailto:|data:", target):
                assert (page.parent / target).resolve().is_relative_to(boundary), (page, target)


def test_a_broken_link_is_found(tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    page = tmp_path / "a.md"
    page.write_text("# One thing\n[ok](#one-thing) [gone](b.md) [bad](a.md#two)\n[t](c.md \"title\") [a](<d.md>)\n<img src=\"e.svg\">\n\n[r]: f.md\n",
                    encoding="utf-8")
    assert [b.split(": ")[1] for b in broken(page)] == ["b.md", "a.md#two", "c.md", "d.md", "e.svg", "f.md"]


# Three rewrites dropped working instructions from these pages, and each time they were put back by hand. Each line here
# is a lesson with a recorded reason (CHANGELOG.md, docs/HISTORY.md). To change one on purpose, change it here in the
# same commit and say why in the changelog.
LESSONS = {
    "SKILL.md": [
        "Cost follows turns times context",
        "a wrong check certifies a wrong patch",
        "Do not use Haiku to draft the check",
        "Never choose it yourself",
        "every model stage sends it to a model",
        "holds only the packets to send",
        "outside the project, the skill folder and any Git checkout",
        "A row with `model_swap` was answered by another model",
        "always ask when it deletes a file",
        "Naming a skill or recipe grants none",
    ],
    "references/full-guide.md": [
        "on the login `CLAUDE_CONFIG_DIR` names",
        "Never pass `--dangerously-skip-permissions`",
        "Stopping a chat's shell may not stop its launcher",
        "Name in its brief the one launcher it may call",
    ],
    "references/workflows.md": [
        "An unread brief is worse than no brief",
        "left unset it falls back to `model`",
        "WITNESS: MATCH",
        '"state": "pending"',
    ],
    "references/commands.md": [
        "A `complete` answer can still list `missing_context`",
        "never skips a packet that already has an answer",
        "switch -c wave/NAME",
        "Every file the glob matches in that folder is sent as one paid agent each",
    ],
    "references/skilled-agents.md": ["away from any repository you value", "Never remove a guard to clear a refusal"],
    "references/complete-loop.md": ["Read only `final/`", "Not yet run", "The conductor is the fifth stage",
                                    "A reviewer that adopts a planted change is not checking", "Apply nothing while the gate is closed"],
}


def test_recorded_lessons_are_still_in_the_guides():
    skill = ROOT / "skills/datasets-frontier-bare-agents"
    missing = [f"{name}: {line}" for name, lines in LESSONS.items()
               for line in lines if line not in " ".join((skill / name).read_text(encoding="utf-8").split())]
    assert missing == [], "a recorded lesson is gone from the guides: " + "; ".join(missing)
