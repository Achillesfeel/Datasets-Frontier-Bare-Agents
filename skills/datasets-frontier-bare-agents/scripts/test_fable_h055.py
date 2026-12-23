import json
import sys
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402


def batch(folder, job, wave, name, payload, body, answer):
    files = {
        "steps.md": workflow.prompt(job, workflow.role_of(wave)),
        f"packets/{name}.md": workflow.packet_text("", workflow.canonical(payload), body),
        "answers/probes.jsonl": json.dumps({"ok": True, "cost_usd": 0.01}) + "\n",
        "answers/results.jsonl": json.dumps({"packet": name + ".md", "ok": True, "cost_usd": 0.02}) + "\n",
        f"answers/{name}.answer.md": json.dumps(answer),
    }
    for rel, text in files.items():
        path = folder / wave / "1" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())


def test_h055_overruled_write_depends_on_checks(tmp_path):
    root, old = tmp_path / "root", tmp_path / "prior"
    root.mkdir()
    (root / "a.py").write_bytes(b"x = 1\n")
    opts = dict(model="m", effort="low", budget_usd=0.5, instruction="")
    waves = {
        "read": {"reader": opts},
        "write": {"w1": opts},
        "review": {"w1": opts},
        "repair": {"retry": opts},
        "recheck": {"retry": opts},
    }
    job = SimpleNamespace(recipe="review", context="", files=["a.py"], editable=["a.py"], root=root, waves=waves,
                          ladder=[], brief=None, request="make x two", check_form="function")
    body = "### a.py\n    1  x = 1\n"
    (old / "input" / "src").mkdir(parents=True)
    (old / "input" / "src" / "a.py").write_bytes(b"x = 1\n")
    (old / "input" / "packet.md").write_bytes(body.encode())
    (old / "plan.json").write_text(json.dumps({"recipe": "review", "stages": waves}))
    (old / "files.json").write_text(json.dumps(["a.py"]))
    batch(old, job, "read", "reader", {}, body, {"status": "unchanged", "edits": [], "reason": "already two"})
    # The earlier free check failed, so the writer was told the reader had been overruled.
    told = {"reader": "already two", "reader_verdict": workflow.OVERRULED.format("exited 1")}
    fix = {"status": "fix", "edits": [{"file": "a.py", "line": 1, "text": "x = 2"}], "reason": "set x"}
    batch(old, job, "write", "w1", told, body, fix)
    prior = workflow.Prior(old, job)
    plan = prior.adjust(dict(ceiling_usd=10.0, agents=5, probes=5, note=""))
    stages = {s["stage"]: s for s in plan["reuse"]["stages"]}
    assert set(stages) == {"read", "write"}, plan["reuse"]
    one = workflow.PROBE + Decimal("0.5")
    # The check runs again and may report another outcome, so this reuse must not be promised.
    assert stages["write"]["depends_on_checks"] is True
    assert ("write", "w1") not in prior.promised
    assert plan["ceiling_usd"] == float(Decimal("10.0") - one)
    assert plan["reuse"]["ceiling_if_checks_repeat_usd"] == float(Decimal("10.0") - 2 * one)
