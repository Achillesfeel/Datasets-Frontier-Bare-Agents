import json
from types import SimpleNamespace

import workflow


def test_x067_appledouble_packet_companion_ignored(tmp_path):
    opts = {"rung1": {"model": "m", "effort": "low", "budget_usd": 1, "instruction": ""}}
    steps, body = "the steps", "### a.py\n    1  x = 1\n"
    originals = {"a.py": b"x = 1\n"}
    folder = tmp_path / "out1" / "write" / "1"
    (folder / "packets").mkdir(parents=True)
    (folder / "answers").mkdir()
    (folder / "steps.md").write_bytes(steps.encode())
    (folder / "packets" / "rung1.md").write_bytes(workflow.packet_text("", "{}", body).encode())
    probe = {"ok": True, "cost_usd": 0.01}
    row = {"packet": "rung1.md", "ok": True, "cost_usd": 0.02}
    (folder / "answers" / "probes.jsonl").write_bytes(json.dumps(probe).encode() + b"\n")
    (folder / "answers" / "results.jsonl").write_bytes(json.dumps(row).encode() + b"\n")
    (folder / "answers" / "rung1.answer.md").write_bytes(b"{}")

    prior = workflow.Prior.__new__(workflow.Prior)
    prior.path = tmp_path / "out1"
    # A ladder job skips the reply parser, which keeps this test on match() alone.
    prior.job = SimpleNamespace(ladder=[(1, "write", "rung1")])
    prior.changed = None
    prior.originals = originals
    prior.body = body
    prior.settings = {"write": {"rung1": {"model": "m", "effort": "low"}}}

    record, why = prior.match("write", opts, steps, body, originals)
    assert record is not None, why  # The fixture itself is a finished batch.

    # What macOS leaves beside rung1.md on exFAT, FAT or SMB: a binary AppleDouble companion.
    companion = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \xff\xfe"
    (folder / "packets" / "._rung1.md").write_bytes(companion)

    record, why = prior.match("write", opts, steps, body, originals)
    assert record is not None, f"AppleDouble companion broke reuse: {why}"
    assert why is None
    assert record["folder"] == folder
    assert record["shown"] == {"rung1": {}}
