"""Offline integration tests. Launches Python fixtures only. Run python -I -B test_workflow.py."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = [sys.executable, "-I", "-B"]
sys.path.insert(0, str(HERE))
from flow_io import load, parse_reply  # noqa: E402

PACK = r"""
import hashlib, json, sys
from pathlib import Path
def flag(k):
    return Path(sys.argv[sys.argv.index(k) + 1])
out, src = flag("--out"), flag("--root")
(out / "src").mkdir(parents=True)
body, hashes = "", {}
for name in json.loads(flag("--files").read_text()):
    raw = (src / name).read_bytes()
    (out / "src" / name).write_bytes(raw)
    hashes[name] = hashlib.sha256(raw).hexdigest()
    body += "### " + name + "\n"
    body += "".join(f"{i:5}  {t}\n" for i,t in enumerate(raw.decode().splitlines(), 1))
(out / "packet.md").write_bytes(body.encode())
(out / "manifest.json").write_text(json.dumps(dict(files=hashes,bytes=len(body.encode()),
    packet_sha256=hashlib.sha256(body.encode()).hexdigest())))
"""
STUB = r"""
import json, sys
from pathlib import Path
def flag(k):
    return sys.argv[sys.argv.index(k)+1]
fixture = json.loads(Path(__file__).with_name("replies.json").read_text())
stage = Path.cwd().parent.name
out = Path(flag("--out-dir"))
out.mkdir()
packets = sorted(Path(flag("--packets-dir")).glob("*.md"))
assert float(flag("--cap-usd"))+1e-8 >= .05+len(packets)*float(flag("--budget-usd"))
assert Path(flag("--prompt-file")).is_file()
if fixture.get("limit") == stage:
    (out / "probes.jsonl").write_text(json.dumps({"ok":False,"cost_usd":None}))
    sys.exit(11)
(out / "probes.jsonl").write_text(json.dumps({"ok":True,"cost_usd":0.002,"input_tokens":50}))
for p in packets:
    reply = fixture[stage + "/" + p.stem]
    body = reply if isinstance(reply, str) else json.dumps(reply)
    (out / (p.stem+".answer.md")).write_bytes(body.encode())
    if fixture.get("missing") == stage:
        continue
    with (out/"results.jsonl").open("a") as f:
        f.write(json.dumps(dict(packet=str(p), ok=True, cost_usd=fixture.get("cost",0.01),
                                input_tokens=100, output_tokens=20)) + "\n")
"""
CHECK = """
from pathlib import Path
p = Path('answer.txt')
assert not Path('scratch').exists()
Path('scratch').write_text('new')
print('check example')
raise SystemExit(0 if p.read_text().splitlines()[0] in ('ok','okay') else 1)
"""
WITNESS = """
import json, sys
from pathlib import Path
w = json.load(sys.stdin)
if w['input'] != [1,2]:
    sys.exit(2)
sys.exit(0 if Path('answer.txt').read_text().startswith('okay') else 1)
"""
APPROVE = {"status": "unchanged", "edits": [], "reason": "approved independently"}
FIRST = b"bad\r\nlast"


def write(text):
    return {
        "status": "fix",
        "edits": [{"file": "answer.txt", "line": 1, "text": text}],
        "reason": "private writer",
    }


def trace(status, quote="ok"):
    return {
        "status": status,
        "input": [1, 2],
        "expected": 3,
        "observed": 3 if status in ("clear", "rebut") else 4,
        "file": "answer.txt",
        "line": 1,
        "quote": quote,
        "reason": "1 + 2 is 3. Inspect the mapped label.",
    }


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "out"
        self.src = self.base / "src"
        self.src.mkdir()
        (self.src / "answer.txt").write_bytes(FIRST)
        (self.src / "locked.txt").write_bytes(b"read only")
        for name, text in {"pack": PACK, "stub": STUB, "check": CHECK, "witness": WITNESS}.items():
            (self.base / f"{name}.py").write_text(text)
        self.job = {
            "root": "src",
            "files": ["answer.txt", "locked.txt"],
            "editable": ["answer.txt"],
            "output": "out",
            "request": "Fix the first label",
            "recipe": "review",
            "prefetch": "pack.py",
            "check": PY + [str(self.base / "check.py")],
            "model": "haiku",
            "budget_usd": 0.1,
            "jobs": 2,
        }
        self.answers = {
            "read/reader": APPROVE,
            "write/w1": write("ok"),
            "write/w2": write("okay"),
            "review/w1": APPROVE,
            "review/w2": APPROVE,
            "contest/judge": {"choice": "A", "reason": "simpler"},
            "repair/retry": write("ok"),
            "recheck/retry": APPROVE,
            "challenge/w1": trace("clear"),
            "challenge/w2": trace("clear"),
            "rechallenge/retry": trace("clear"),
            "adjudicate/w1": trace("sustain"),
        }

    def cli(self, *args, code=0):
        (self.base / "job.json").write_text(json.dumps(self.job))
        (self.base / "replies.json").write_text(json.dumps(self.answers))
        proc = subprocess.run(
            [*PY, HERE / "workflow.py", *args, "job.json", "--launcher", "stub.py"],
            cwd=self.base,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        self.assertEqual((self.src / "answer.txt").read_bytes(), FIRST)
        return json.loads(proc.stdout) if proc.stdout else {}

    def execute(self, code=0):
        self.cli("run", "--execute", "--cap-usd", "5", code=code)
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["exit"], code)
        self.assertEqual((self.out / "selected.patch").exists(), result["verdict"] == "fix")
        self.assertTrue((self.out / "SUMMARY.md").is_file())
        return result

    def test_no_implicit_spend(self):
        self.job.update(recipe="contest", writers=[{}, {"model": "sonnet", "budget_usd": 0.25}])
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (8, 7, 1.3))
        self.cli("run", "--cap-usd", "5", code=2)
        self.cli("run", "--execute", "--cap-usd", "1.29", code=3)
        self.assertFalse(self.out.exists())

    def test_invalid_config_before_launch(self):
        for args in (
            {"files": ["../x"]},
            {"output": "src/result"},
            {"check": "echo hi"},
            {"apply": True},
            {"jobs": False},
            {"budget_usd": -0.1},
            {"recipe": "contest", "writers": [{}]},
        ):
            old = self.job.copy()
            self.job.update(args)
            self.cli("plan", code=2)
            self.job = old
        self.assertFalse(self.out.exists())

    def test_quick_patch_and_retry_preserves_old_output(self):
        self.job.update(recipe="quick")
        edits = self.answers["write/w1"]["edits"]
        edits.append({"file": "answer.txt", "line": 2, "text": "end"})
        edits[0]["text"] = "ok\ninside"
        result = self.execute()
        self.assertEqual(
            (result["input_tokens"], result["output_tokens"], result["reported_usd"]), (150, 20, 0.012)
        )
        self.assertEqual((self.out / "builds/final/src/answer.txt").read_bytes(), b"ok\r\ninside\r\nend")
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("US$0.012000", summary)
        self.assertIn("separate approval", summary)
        before = (self.out / "selected.patch").read_bytes()
        self.assertIn(b"+end\n\\ No newline at end of file", before)
        self.cli("run", "--execute", "--cap-usd", "5", code=2)
        self.assertEqual((self.out / "selected.patch").read_bytes(), before)

    def test_failed_build_skips_review_and_repairs_once(self):
        self.answers["write/w1"] = APPROVE
        result = self.execute()
        self.assertEqual(result["selected"], "retry")
        self.assertFalse((self.out / "review").exists())
        self.assertTrue((self.out / "recheck").is_dir())
        self.assertNotIn("check example", (self.out / "repair/1/packets/retry.md").read_text())

    def test_review_rejection_requires_second_review(self):
        self.answers["review/w1"] = self.answers["recheck/retry"] = dict(APPROVE, status="fix")
        self.assertEqual(len(self.execute(6)["candidates"]), 2)

    def test_final_recheck_fails_closed(self):
        (self.base / "check.py").write_text(
            "from pathlib import Path\nassert Path.cwd().parent.name != 'final'"
        )
        self.execute(6)

    def test_reported_overrun_blocks_next_wave(self):
        self.answers.update(cost=5)
        result = self.execute(3)
        self.assertEqual(result["reported_usd"], 5.002)
        self.assertFalse((self.out / "write").exists())

    def test_invalid_cost_stops_as_missing(self):
        self.answers.update(cost="unknown")
        result = self.execute(4)
        self.assertEqual(result["reserved_usd"], 0.1)
        self.assertFalse((self.out / "write").exists())

    def test_verified_unchanged_has_no_patch(self):
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["write/w1"] = APPROVE
        self.assertEqual(self.execute()["verdict"], "unchanged")

    def test_no_change_cannot_pass_failed_check(self):
        self.job["recipe"] = "quick"
        self.answers["write/w1"] = APPROVE
        self.execute(6)

    def test_unknown_cost_reserved(self):
        self.answers.update(cost=None)
        result = self.execute()
        self.assertEqual((result["unknown"], result["reserved_usd"]), (3, 0.3))

    def test_missing_receipt(self):
        self.answers.update(missing="read")
        result = self.execute(4)
        self.assertEqual(result["unknown"], 1)
        self.assertFalse((self.out / "write").exists())

    def test_usage_limit(self):
        self.answers.update(limit="read")
        result = self.execute(11)
        self.assertEqual(result["reserved_usd"], 0.05)
        self.assertFalse((self.out / "write").exists())

    def test_bad_edits(self):
        for i, edit in enumerate(
            ({"line": True}, {"file": "locked.txt"}, {"line": 3}, {"text": "bad"}, {"file": "../outside"})
        ):
            self.job.update(recipe="quick", output=f"bad{i}")
            self.out = self.base / self.job["output"]
            answer = self.answers["write/w1"] = write("ok")
            answer["edits"][0].update(edit)
            self.execute(4)
            self.assertFalse((self.out / "builds").exists())

    def test_contest_blind_and_exact(self):
        self.job.update(recipe="contest")
        result = self.execute()
        self.assertEqual(len(result["calls"]), 10)
        body = (self.out / "contest/1/packets/judge.md").read_text()
        self.assertNotIn("private writer", body)
        self.assertNotIn("approved independently", body)
        self.assertNotIn("haiku", body)
        data = json.loads(body.splitlines()[3])
        self.assertEqual(data["A"].encode(), (self.out / "selected.patch").read_bytes())

    def test_only_one_passing_skips_judge(self):
        self.job.update(recipe="contest")
        self.answers["write/w2"] = write("fails")
        result = self.execute()
        self.assertEqual(result["selected"], "w1")
        self.assertFalse((self.out / "contest").exists())
        self.assertFalse((self.out / "review/1/packets/w2.md").exists())

    def test_mixed_model_contest_with_challenges(self):
        self.job.update(
            recipe="contest", adversarial=True, writers=[{}, {"model": "sonnet", "effort": "high"}]
        )
        self.witness()
        self.job["recipe"] = "contest"
        self.answers["challenge/w2"] = trace("challenge", "okay")
        result = self.execute()
        self.assertEqual(result["selected"], "w1")
        self.assertEqual(result["candidates"]["w2"]["witness_exit"], 0)
        self.assertTrue((self.out / "write/2/answers/w2.answer.md").exists())
        self.assertFalse((self.out / "repair").exists())
        self.assertFalse((self.out / "contest").exists())

    def test_disputed_input_cannot_change(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["adjudicate/w1"] = dict(trace("rebut"), input=[2, 3])
        self.execute(4)

    def test_adversarial_true_challenge(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["write/w1"] = write("okay")
        result = self.execute()
        self.assertEqual(result["selected"], "retry")
        self.assertIn("rechallenge", [s["stage"] for s in result["stages"]])
        body = (self.out / "challenge/1/packets/w1.md").read_text()
        self.assertNotIn("approved independently", body)
        self.assertNotIn("private writer", body)

    def test_adversarial_false_challenge(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["adjudicate/w1"] = trace("rebut")
        self.assertEqual(self.execute()["selected"], "w1")
        self.assertFalse((self.out / "repair").exists())

    def test_complete_fences_all_roles_and_false_objection(self):
        self.job.update(recipe="contest", adversarial=True)
        dispute = dict(trace("challenge"), reason='The line says "ok", but the input might fail.')
        self.answers["challenge/w1"] = dispute
        self.answers["adjudicate/w1"] = trace("rebut")
        for i, (key, obj) in enumerate(self.answers.items()):
            label = ("json", "", "JSON")[i % 3]
            self.answers[key] = f"  ```{label}\r\n{json.dumps(obj, indent=2)}\r\n```\r\n"
        result = self.execute()
        stages = {s["stage"] for s in result["stages"] if s.get("fenced_replies")}
        self.assertEqual(stages, {"read", "write", "review", "challenge", "adjudicate", "contest"})
        self.assertEqual(result["candidates"]["w1"]["challenge"], dispute)
        self.assertTrue(result["candidates"]["w1"]["eligible"])
        self.assertEqual(result["candidates"]["w1"]["adjudicate"]["status"], "rebut")
        raw = self.out / "challenge/1/answers/w1.answer.md"
        self.assertEqual(raw.read_bytes(), self.answers["challenge/w1"].encode())
        self.assertIn("Markdown fence", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_fences_do_not_relax_json(self):
        path = self.base / "answer.md"
        good = json.dumps(APPROVE)
        wrapped = "```json\n" + good + "\n```"
        path.write_text(good)
        self.assertEqual(parse_reply(path), APPROVE)
        path.write_text(wrapped)
        with self.assertRaises(ValueError):
            load(path)
        for text in (
            wrapped.replace("json", "python"),
            wrapped.replace("json", "jsonc"),
            wrapped[:-1],
            "```json\n" + good[:-1] + "\n```",
            "before\n" + wrapped,
            wrapped + "\nafter",
            wrapped + "\n" + wrapped,
            wrapped + good,
            good + good,
            "```\n" + good + good + "\n```",
            "```\n[]\n```",
            wrapped.replace("```", "~~~"),
            "```json " + good + " ```",
            wrapped.replace(good, '{"status":"fix",' + good[1:]),
            *(
                wrapped.replace('"edits": []', '"edits": [' + n + "]")
                for n in ("NaN", "Infinity", "-Infinity", "1e999")
            ),
        ):
            with self.subTest(raw=text), self.assertRaises(ValueError):
                path.write_text(text)
                parse_reply(path)

    def test_receipts_still_reject_fences(self):
        script = STUB + r"""
ledger = out / "results.jsonl"
ledger.write_text("```json\n" + ledger.read_text() + "```\n")
"""
        (self.base / "stub.py").write_text(script)
        result = self.execute(4)
        self.assertIn("missing or failed receipt", result["reason"])
        self.assertEqual(result["stages"][1]["exit"], 0)
        self.assertFalse((self.out / "write").exists())

    def test_fence_does_not_excuse_a_false_citation(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = "```json\n" + json.dumps(trace("challenge", "absent")) + "\n```"
        self.execute(4)
        self.assertFalse((self.out / "adjudicate").exists())

    def test_bad_evidence(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("clear", "does not exist")
        self.execute(4)

    def test_insufficient_evidence(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = {"status": "insufficient", "reason": "missing sample"}
        self.execute(6)

    def witness(self):
        self.job.update(recipe="adversarial", witness_check=[*PY, str(self.base / "witness.py")])

    def test_local_witness_blocks_incorrect_clear(self):
        self.witness()
        self.answers["write/w1"] = write("okay")
        self.execute(6)

    def test_local_witness_disproves_objection(self):
        self.witness()
        self.assertEqual(self.cli("plan")["agents"], 7)
        self.answers["challenge/w1"] = trace("challenge")
        result = self.execute()
        self.assertEqual(result["candidates"]["w1"]["witness_exit"], 1)
        self.assertFalse((self.out / "adjudicate").exists())

    def test_local_witness_supports_objection(self):
        self.witness()
        self.answers["challenge/w1"] = trace("challenge")
        self.answers["write/w1"] = write("okay")
        result = self.execute()
        self.assertEqual(result["candidates"]["w1"]["witness_exit"], 0)
        self.assertEqual(result["selected"], "retry")

    def test_local_witness_invalid_input(self):
        self.witness()
        self.answers["challenge/w1"]["input"] = []
        self.execute(6)


if __name__ == "__main__":
    unittest.main()
