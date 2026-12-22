import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402


def test_h054_damaged_evidence_line_is_a_miss_not_a_crash(tmp_path):
    opts = {"rung2": {"model": "m", "effort": "low", "budget_usd": 0.1, "instruction": "focus"}}
    folder = tmp_path / "repair2" / "1"
    (folder / "packets").mkdir(parents=True)
    (folder / "answers").mkdir()
    (folder / "steps.md").write_bytes(b"steps")
    (folder / "answers" / "probes.jsonl").write_bytes(b'{"ok": true, "cost_usd": 0.01}\n')
    (folder / "answers" / "results.jsonl").write_bytes(b'{"packet": "rung2.md", "ok": true, "cost_usd": 0.02}\n')
    (folder / "answers" / "rung2.answer.md").write_bytes(b"anything")
    packet = folder / "packets" / "rung2.md"

    prior = workflow.Prior.__new__(workflow.Prior)
    prior.path, prior.changed, prior.originals = tmp_path, None, {}
    prior.settings = {"repair2": dict(opts)}
    prior.job = types.SimpleNamespace(ladder=[(1, "write", "rung1"), (2, "repair2", "rung2")])

    # Intact evidence line: the batch is reusable and its evidence is returned parsed.
    packet.write_bytes(workflow.packet_text("focus", '{"a": 1}', "BODY\n").encode())
    record, why = prior.match("repair2", opts, "steps", "BODY\n", {}, None)
    assert why is None and record["shown"] == {"rung2": {"a": 1}}

    # Truncated evidence line, receipts intact: a plan (payloads=None) must report a miss, not raise.
    packet.write_bytes(workflow.packet_text("focus", '{"proposal": ', "BODY\n").encode())
    record, why = prior.match("repair2", opts, "steps", "BODY\n", {}, None)
    assert record is None
    assert why == "its earlier reply is damaged or cannot be used"
