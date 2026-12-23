from decimal import Decimal
from types import SimpleNamespace

import workflow


def test_h056_challenge_size_checked_before_paid_calls(tmp_path, monkeypatch):
    raw = b"value = 12345\n" * 2000
    originals = {"a.py": raw}
    body = "### a.py\n" + "".join(f"{i:5}  {t}\n" for i, t in enumerate(raw.decode().splitlines(), 1))
    s = dict(model="m", effort="low", budget_usd=1.0, instruction="")
    job = SimpleNamespace(context="",
        output=tmp_path / "out",
        root=tmp_path,
        launcher=tmp_path / "launcher.py",
        ladder=[],
        challenge=True,
        witness=None,
        recipe="adversarial",
        request="fix it",
        brief=None,
        files=["a.py"],
        editable=["a.py"],
        jobs=1,
        check_form="script",
        waves={
            "read": {"reader": s},
            "write": {"w1": s},
            "review": {"w1": s},
            "challenge": {"w1": s},
            "adjudicate": {"w1": s},
        },
    )
    small = workflow.packet_text("", workflow.canonical({"reader": "x" * 50}), body)
    limit = 500 + max(
        len(workflow.build_prompt(workflow.prompt(job, role), small).encode()) for role in ("read", "write", "review")
    )
    monkeypatch.setattr(workflow, "CANNOT_FIT_BYTES", limit)
    monkeypatch.setattr(workflow, "snapshot", lambda job: (originals, body))
    monkeypatch.setattr(workflow, "verify", lambda *a, **k: None)
    paid = []

    def fake_run(cmd, **kwargs):
        paid.append(cmd)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(workflow.subprocess, "run", fake_run)
    run = workflow.Run(job, Decimal("100"))
    error = None
    try:
        run.execute()
    except Exception as exc:
        error = exc
    assert paid == [], "a paid wave was launched although the challenge prompt cannot fit"
    assert error is not None and "challenge prompt too large" in str(error)
