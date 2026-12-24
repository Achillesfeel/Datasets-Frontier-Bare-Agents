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
    (out / "src" / name).parent.mkdir(parents=True, exist_ok=True)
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
Path(__file__).with_name("launched").touch()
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
if Path('answer.txt').read_text().startswith('okay'):
    sys.exit(0)
print('WITNESS: MATCH')
sys.exit(1)
"""
APPROVE = {"status": "unchanged", "edits": [], "reason": "approved independently"}
DRAFT = "## Goal\nThe label reads ok.\n\n## Must hold\n- Only line 1 changes?\n\n## Keep\n- The last line."
CONFIRMED = DRAFT.replace("?", ".")
SCRIPT = """from pathlib import Path
Path("RAN").write_text("the draft must never run")
assert Path("answer.txt").read_text().startswith("ok"), "label reads ok"
"""
FUNCTION = """def check(m):
    assert m["price-list"].total([1, 2]) == 3, "Must hold: the total adds up"
    assert m["tax"].rate() == 2, "Keep: the rate stays"
"""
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
        # System temp: a read-only install still runs, and a killed run leaves nothing beside the shipped scripts.
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()  # workflow.py compares resolved paths, and TEMP can be an 8.3 name.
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
            "challenge/w2": trace("clear", "okay"),
            "rechallenge/retry": trace("clear"),
            "adjudicate/w1": trace("sustain"),
            "write/rung1": write("ok"),
            "repair2/rung2": write("ok"),
            "repair3/rung3": write("ok"),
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
        self.stderr = proc.stderr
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
        (self.base / "x").write_text("outside")  # It exists, so only the path rule can refuse it.
        clean = self.job
        for args, rule in (
            ({"files": ["answer.txt", "locked.txt", "../x"]}, "invalid or missing relative file '../x'"),
            ({"output": "src/result"}, "fresh output directory outside root"),
            ({"check": "echo hi"}, "checks must be trusted argv lists"),
            ({"apply": True}, "unknown job keys ['apply']"),
            ({"jobs": False}, "invalid jobs count"),
            ({"budget_usd": -0.1}, "expected a positive USD amount"),
            ({"recipe": "contest", "writers": [{}]}, "contest needs 2 to 10 writers"),
        ):
            with self.subTest(args=args):
                self.job = {**clean, **args}  # Built per case: a red case must not leave its fault for the next.
                # Exit 2 is also a run without --execute, so each path must name its own rule.
                for command in (("plan",), ("run", "--execute", "--cap-usd", "5")):
                    self.cli(*command, code=2)
                    self.assertIn(rule, self.stderr, command)
        self.assertFalse((self.base / "launched").exists())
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
        self.answers["read/reader"] = dict(APPROVE, status="fix")  # Reach a writer: only a patch has a final check.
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
        self.answers["read/reader"] = dict(APPROVE, status="fix")  # The writer, not the reader, finds it met.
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
        # Exit 4 is also a missing receipt, so each case names its rule. A job cannot list "../outside" as
        # editable, so the allowlist is the only guard an edit's path meets.
        for i, (edit, rule) in enumerate((
            ({"line": True}, "invalid or duplicate line"),
            ({"file": "locked.txt"}, "edit outside editable paths"),
            ({"line": 3}, "line outside answer.txt"),
            ({"text": "bad"}, "a fix must change at least one line"),
            ({"file": "../outside"}, "edit outside editable paths"),
        )):
            with self.subTest(edit=edit):
                self.job.update(recipe="quick", output=f"bad{i}")
                self.out = self.base / self.job["output"]
                answer = self.answers["write/w1"] = write("ok")
                answer["edits"][0].update(edit)
                self.assertEqual(self.execute(4)["reason"], rule)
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
        for stage in ("challenge/w1", "adjudicate/w1"):  # The proposed line reads "okay", and a quote is the whole line.
            self.answers[stage] = dict(self.answers[stage], quote="okay")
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
        self.assertEqual(self.execute(4)["reason"], "challenge citation does not match")
        self.assertFalse((self.out / "adjudicate").exists())

    def test_bad_evidence(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = trace("clear", "does not exist")
        # Exit 4 is any stop, so the reason must be the citation.
        self.assertEqual(self.execute(4)["reason"], "challenge citation does not match")
        self.assertFalse((self.out / "adjudicate").exists())

    def test_insufficient_evidence(self):
        self.job.update(recipe="adversarial")
        self.answers["challenge/w1"] = {"status": "insufficient", "reason": "missing sample"}
        self.assertEqual(self.execute(6)["reason"], "insufficient evidence: missing sample")

    def witness(self):
        self.job.update(recipe="adversarial", witness_check=[*PY, str(self.base / "witness.py")])

    def test_local_witness_blocks_incorrect_clear(self):
        self.witness()
        self.answers["write/w1"] = write("okay")
        for stage in ("challenge/w1", "adjudicate/w1"):  # The proposed line reads "okay", and a quote is the whole line.
            self.answers[stage] = dict(self.answers[stage], quote="okay")
        self.assertEqual(self.execute(6)["reason"], "witness blocked w1, exit 0")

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
        for stage in ("challenge/w1", "adjudicate/w1"):  # The proposed line reads "okay", and a quote is the whole line.
            self.answers[stage] = dict(self.answers[stage], quote="okay")
        result = self.execute()
        self.assertEqual(result["candidates"]["w1"]["witness_exit"], 0)
        self.assertEqual(result["selected"], "retry")

    def test_local_witness_invalid_input(self):
        self.witness()
        self.answers["challenge/w1"]["input"] = []
        self.assertEqual(self.execute(6)["reason"], "witness blocked w1, exit 2")

    def packet(self, stage, name):
        """The untrusted evidence a worker received."""
        return json.loads((self.out / stage / "1/packets" / f"{name}.md").read_text().splitlines()[3])

    def test_reader_brief_reaches_every_reviewer(self):
        """B2-7: reviewers judged without the reader's criteria."""
        self.answers["read/reader"] = dict(APPROVE, status="fix", reason="line 1 must read ok")
        self.answers["review/w1"] = dict(APPROVE, status="fix", reason="blocked")
        for recipe in ("review", "adversarial"):
            with self.subTest(recipe=recipe):
                self.job.update(recipe=recipe, output=recipe)
                self.out = self.base / recipe
                result = self.execute()
                self.assertEqual(self.packet("write", "w1"), {"reader": "line 1 must read ok"})
                for stage, name in (("review", "w1"), ("recheck", "retry")):
                    body = self.packet(stage, name)
                    self.assertEqual(body.get("brief"), {"reader": "line 1 must read ok"})
                    self.assertNotIn("private writer", json.dumps(body))
                self.assertNotIn("baseline", [s["stage"] for s in result["stages"]])

    def test_reader_unchanged_with_passing_check_skips_the_writer(self):
        """B2-7: a reader that said no change is needed still paid for a writer."""
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["read/reader"] = dict(APPROVE, reason="already met")
        for recipe, stages in (("review", ["read", "review"]), ("adversarial", ["read", "review", "challenge"])):
            with self.subTest(recipe=recipe):
                self.job.update(recipe=recipe, output=recipe)
                self.out = self.base / recipe
                self.answers["challenge/reader"] = trace("clear", "bad")
                self.answers["review/reader"] = APPROVE
                result = self.execute()
                self.assertFalse((self.out / "write").exists())
                self.assertEqual((result["verdict"], result["selected"]), ("unchanged", "reader"))
                self.assertEqual([c["stage"] for c in result["calls"]], [s for s in stages for _ in range(2)])
                body = self.packet("review", "reader")
                self.assertEqual((body["proposal"], body["brief"]["reader"]), ("(unchanged)", "already met"))
                self.assertIn("no writer was called", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_rejected_reader_unchanged_uses_the_one_repair(self):
        """A reader that is wrong about a weak check cannot end the run by itself."""
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["review/reader"] = dict(APPROVE, status="fix", reason="line 1 is still bad")
        result = self.execute()
        self.assertEqual((result["verdict"], result["selected"]), ("fix", "retry"))
        self.assertFalse((self.out / "write").exists())
        self.assertIn("line 1 is still bad", (self.out / "repair/1/packets/retry.md").read_text())
        self.assertLessEqual(len(result["calls"]), self.cli_plan_calls())

    def cli_plan_calls(self):
        plan = json.loads((self.out / "plan.json").read_text())
        return plan["agents"] + plan["probes"]

    def test_reader_unchanged_with_failing_check_is_overruled(self):
        result = self.execute()
        self.assertEqual((result["verdict"], result["selected"]), ("fix", "w1"))
        self.assertEqual([s.get("exit") for s in result["stages"] if s["stage"] == "baseline"], [1])
        self.assertNotIn("reader", result["candidates"])
        for stage in ("write", "review"):
            body = self.packet(stage, "w1")
            self.assertIn("exited 1 on the untouched files", json.dumps(body))
        self.assertIn("overruled", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_reader_unchanged_with_hanging_check_still_gets_a_writer(self):
        self.job["check_timeout"] = 5
        (self.base / "slow.py").write_text(
            "import time\nfrom pathlib import Path\n"
            "if Path('answer.txt').read_text().startswith('bad'):\n    time.sleep(30)\n"
        )
        self.job["check"] = PY + [str(self.base / "slow.py")]
        self.assertEqual(self.execute()["selected"], "w1")
        self.assertIn("timed out on the untouched files", json.dumps(self.packet("write", "w1")))

    def test_reader_unchanged_with_a_check_that_cannot_run_stops_before_a_writer(self):
        """A check that never started says nothing about the reader."""
        (self.base / "broken.exe").write_bytes(b"\x00not a program")
        (self.base / "broken.exe").chmod(0o755)
        for i, (recipe, check) in enumerate((
            ("review", PY + ["no_such_check.py"]),
            ("adversarial", PY + ["no_such_check.py"]),
            ("review", [str(self.base / "broken.exe")]),
        )):
            with self.subTest(recipe=recipe, check=check):
                self.job.update(recipe=recipe, check=check, output=f"cannot{i}")
                self.out = self.base / f"cannot{i}"
                result = self.execute(4)
                self.assertEqual({c["stage"] for c in result["calls"]}, {"read"})
                self.assertFalse((self.out / "write").exists())
                self.assertIn("the check cannot run on the untouched files", result["reason"])
                self.assertNotIn("overruled", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_summary_claims_no_stage_that_a_limit_stopped(self):
        self.answers["limit"] = "write"
        self.execute(11)
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        # The whole sentence: a phrase the tool never prints cannot be shown absent.
        self.assertIn(
            "\nThe reader said no change is needed. The check exited 1 on the untouched files, "
            "so that verdict was overruled and a writer was needed.\n",
            summary,
        )
        self.assertIn("| Write | w1 | Exit 11 |", summary)
        self.job.update(check=PY + ["-c", "pass"], output="passing")
        self.out = self.base / "passing"
        self.answers["limit"] = "review"
        self.execute(11)
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn(
            "\nThe reader said no change is needed. The check exited 0 on the untouched files, "
            "so no writer was called and that verdict needed a review.\n",
            summary,
        )
        self.assertIn("| Review | reader | Exit 11 |", summary)

    def test_contest_writers_run_whatever_the_reader_says(self):
        self.job.update(recipe="contest", check=PY + ["-c", "pass"])
        result = self.execute()
        self.assertEqual(set(result["candidates"]), {"w1", "w2"})
        self.assertEqual(self.packet("review", "w2")["brief"], {"reader": APPROVE["reason"]})

    def test_review_can_drop_the_reader(self):
        self.assertEqual((self.cli("plan")["agents"], self.cli("plan")["probes"]), (5, 5))
        self.job["stages"] = {"read": False}
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"]), (4, 4))
        self.assertNotIn("read", plan["stages"])
        result = self.execute()
        self.assertEqual((result["selected"], len(result["calls"])), ("w1", 4))
        self.assertFalse((self.out / "read").exists())
        self.assertNotIn("brief", self.packet("review", "w1"))
        for extra in ({"recipe": "adversarial"}, {"recipe": "contest"}, {"stages": {"read": 0}}, {"stages": {"review": False}}):
            with self.subTest(extra=extra):
                old = self.job.copy()
                self.job.update(extra, output="other")
                self.cli("plan", code=2)
                self.job = old

    def gated(self, **extra):
        self.job.update(recipe="gated", ladder=["haiku", "sonnet", "opus"], **extra)

    def rungs(self, result):
        return [(r["rung"], r["model"], r["outcome"]) for r in result["ladder"]]

    def test_gated_plan_shows_every_rung(self):
        self.gated()
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (3, 3, 0.45))
        self.assertEqual([r["model"] for r in plan["ladder"]], ["haiku", "sonnet", "opus"])
        self.assertEqual([r["ceiling_usd"] for r in plan["ladder"]], [0.15, 0.15, 0.15])
        self.assertFalse(plan["share_check_output"])
        self.assertFalse(plan["stop_if_baseline_passes"])
        self.job["share_check_output"] = True
        self.assertTrue(self.cli("plan")["share_check_output"])
        for args in (
            {"ladder": []},
            {"ladder": ["gpt"]},
            {"ladder": "haiku"},
            {"ladder": [{"temperature": 1}]},
            {"stages": {"review": {}}},
            {"stop_if_baseline_passes": "yes"},
            {"recipe": "quick"},
            {"recipe": "review", "ladder": None, "stop_if_baseline_passes": True},
        ):
            old = json.loads(json.dumps(self.job))
            self.job.update(args)
            self.job = {k: v for k, v in self.job.items() if v is not None}
            self.cli("plan", code=2)
            self.job = old
        self.assertFalse(self.out.exists())

    def test_gated_first_rung_passes_without_review(self):
        self.gated()
        result = self.execute()
        self.assertEqual((result["selected"], result["passed_rung"], result["baseline_exit"]), ("rung1", 1, 1))
        stages = [s["stage"] for s in result["stages"]]
        self.assertLess(stages.index("baseline"), stages.index("write"))
        self.assertEqual(self.rungs(result), [(1, "haiku", "passed"), (2, "sonnet", "not run"), (3, "opus", "not run")])
        self.assertEqual(result["ladder"][0]["reported_usd"], 0.012)
        self.assertEqual(len(result["calls"]), 2)
        for folder in ("read", "review", "recheck", "repair2", "repair3"):
            self.assertFalse((self.out / folder).exists(), folder)
        self.assertTrue((self.out / "builds/baseline/check.log").is_file())
        self.assertIn("Rung 1 (haiku) passed", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_gated_failed_check_climbs_with_check_output(self):
        self.gated(share_check_output=True)
        self.answers["write/rung1"] = write("fails")
        self.answers["repair2/rung2"] = write("okay")
        result = self.execute()
        self.assertEqual((result["selected"], result["passed_rung"]), ("rung2", 2))
        self.assertEqual(self.rungs(result), [(1, "haiku", "failed"), (2, "sonnet", "passed"), (3, "opus", "not run")])
        self.assertEqual([r["reported_usd"] for r in result["ladder"]], [0.012, 0.012, 0])
        packet = (self.out / "repair2/1/packets/rung2.md").read_text()
        self.assertIn("check example", packet)
        self.assertIn('"text": "fails"', packet)
        self.assertIn("Fix the first label", (self.out / "repair2/1/steps.md").read_text())
        launch = [s for s in result["stages"] if s["stage"] == "repair2"][0]
        self.assertEqual(launch["model"], "sonnet")
        self.assertFalse((self.out / "repair3").exists())

    def test_gated_malformed_rungs_fail_and_exhaustion_stops(self):
        self.gated()
        self.answers["write/rung1"] = "not json"
        self.answers["repair2/rung2"] = dict(write("ok"), edits=[{"file": "answer.txt", "line": 9, "text": "ok"}])
        self.answers["repair3/rung3"] = APPROVE  # Unchanged still fails the check on the originals.
        result = self.execute(6)
        self.assertEqual(result["verdict"], "stopped")
        self.assertIsNone(result["passed_rung"])
        self.assertEqual([r["outcome"] for r in result["ladder"]], ["failed"] * 3)
        self.assertIn("malformed", result["ladder"][0]["failure"])
        self.assertIn("line outside", result["ladder"][1]["failure"])
        self.assertIn("check exit 1", result["ladder"][2]["failure"])
        self.assertIn("ladder exhausted", result["reason"])
        self.assertIn("malformed", (self.out / "repair2/1/packets/rung2.md").read_text())

    def test_gated_check_timeout_fails_the_rung(self):
        self.gated(check_timeout=5)  # Every check gets this limit, and a busy PC can take over 1 s to start Python.
        (self.base / "slow.py").write_text(
            "import time\nfrom pathlib import Path\n"
            "first = Path('answer.txt').read_text().splitlines()[0]\n"
            "if first == 'slow':\n    time.sleep(30)\nraise SystemExit(first != 'ok')\n"
        )
        self.job["check"] = PY + [str(self.base / "slow.py")]
        self.answers["write/rung1"] = write("slow")
        result = self.execute()
        self.assertEqual(result["passed_rung"], 2)
        self.assertIn("timed out", result["ladder"][0]["failure"])

    def test_gated_launch_fault_stops_instead_of_climbing(self):
        self.gated()
        self.answers.update(missing="write")
        result = self.execute(4)
        self.assertFalse((self.out / "repair2").exists())
        self.assertEqual(result["ladder"][0]["reserved_usd"], 0.1)

    def test_gated_baseline_pass_can_stop_for_free(self):
        self.gated(stop_if_baseline_passes=True)
        self.job["check"] = PY + ["-c", "pass"]
        result = self.execute()
        self.assertEqual((result["verdict"], result["baseline_exit"], result["calls"]), ("already_passes", 0, []))
        self.assertEqual(result["reported_usd"], 0)
        self.assertFalse((self.out / "write").exists())
        self.assertIn("# Already passes", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_gated_baseline_pass_flags_unchanged(self):
        self.gated()
        self.job["check"] = PY + ["-c", "pass"]
        self.answers["write/rung1"] = APPROVE
        result = self.execute()
        self.assertEqual((result["verdict"], result["baseline_exit"]), ("unchanged", 0))
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("already passed on the untouched files", summary)

    def test_gated_keeps_the_check_log_private_unless_asked(self):
        self.gated()
        self.answers["write/rung1"] = write("fails")
        self.answers["repair2/rung2"] = write("okay")
        result = self.execute()
        self.assertEqual(result["passed_rung"], 2)
        packet = (self.out / "repair2/1/packets/rung2.md").read_text()
        self.assertNotIn("check example", packet)
        self.assertIn('"text": "fails"', packet)

    def test_gated_check_that_cannot_run_stops_before_any_paid_call(self):
        self.gated()
        self.job["check"] = PY + ["no_such_check.py"]
        result = self.execute(4)
        self.assertEqual(result["calls"], [])
        self.assertEqual(result["reported_usd"], 0)
        self.assertFalse((self.out / "write").exists())
        self.assertIn("cannot run", result["reason"])

    def brief(self, code=0, cap="0.15"):
        self.answers.setdefault("brief/draft", DRAFT)
        printed = self.cli("brief", "--execute", "--cap-usd", cap, code=code)
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["exit"], code)
        self.assertEqual((self.out / "BRIEF.draft.md").exists(), code == 0)
        for folder in ("read", "write", "builds"):
            self.assertFalse((self.out / folder).exists(), folder)
        return printed, result

    def test_brief_plan_is_free(self):
        plan = self.cli("brief")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (1, 1, 0.15))
        self.assertEqual(plan["stages"]["brief"]["draft"]["model"], "haiku")
        self.job.update(brief_model="sonnet", effort="high")
        settings = self.cli("brief")["stages"]["brief"]["draft"]
        self.assertEqual((settings["model"], settings["effort"], settings["budget_usd"]), ("sonnet", "high", 0.1))
        self.cli("brief", "--execute", code=2)
        self.cli("brief", "--execute", "--cap-usd", "0.14", code=3)
        for model in ("gpt", "", 3):
            self.job["brief_model"] = model
            self.cli("brief", code=2)
        self.assertFalse(self.out.exists())

    def test_brief_writes_one_recorded_draft(self):
        self.job["brief_model"] = "sonnet"
        printed, result = self.brief()
        self.assertEqual(Path(printed["draft"]), self.out / "BRIEF.draft.md")
        self.assertEqual((printed["reported_usd"], printed["warnings"]), (0.012, []))
        self.assertEqual((self.out / "BRIEF.draft.md").read_text(encoding="utf8"), DRAFT + "\n")
        self.assertEqual([(c["name"], c["model"], c["cost_usd"]) for c in result["calls"]],
                         [("probe", "sonnet", 0.002), ("draft", "sonnet", 0.01)])
        steps = (self.out / "brief/1/steps.md").read_text()
        for text in ("Fix the first label", "Goal", "Must hold", "Keep", "120 words", "question mark"):
            self.assertIn(text, steps)
        self.assertIn("### answer.txt", (self.out / "brief/1/packets/draft.md").read_text())
        self.assertIn("BRIEF.draft.md", (self.out / "SUMMARY.md").read_text(encoding="utf8"))
        before = (self.out / "result.json").read_bytes()
        self.cli("brief", "--execute", "--cap-usd", "5", code=2)
        self.cli("brief", code=2)
        self.assertEqual((self.out / "result.json").read_bytes(), before)

    def test_brief_unknown_cost_is_reserved(self):
        self.answers["cost"] = None
        printed, result = self.brief()
        self.assertEqual((printed["unknown"], printed["reserved_usd"]), (1, 0.1))
        self.assertEqual(result["calls"][1]["reserved_usd"], 0.1)

    def test_brief_failures_leave_no_draft(self):
        clean = self.answers.copy()
        for i, (fault, code) in enumerate((
            ({"limit": "brief"}, 11),
            ({"missing": "brief"}, 4),
            ({"brief/draft": " \n"}, 4),
            ({"cost": 5}, 3),
        )):
            with self.subTest(fault=fault):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers = {**clean, **fault}  # Built per case: a red case must not leave its fault for the next.
                printed, result = self.brief(code)
                self.assertIsNone(printed["draft"])
                self.assertEqual(result["verdict"], "stopped")

    def test_brief_keeps_an_off_format_draft_with_warnings(self):
        self.answers["brief/draft"] = "## Goal\n" + "word " * 130
        printed, _ = self.brief()
        self.assertEqual(len(printed["warnings"]), 2)

    def test_brief_does_not_touch_the_confirmed_file(self):
        self.job["brief_file"] = "BRIEF.md"  # Named ahead of time. The user has not written it yet.
        self.brief()
        self.assertFalse((self.base / "BRIEF.md").exists())

    def test_confirmed_brief_follows_the_request_in_every_prompt(self):
        self.job.update(recipe="adversarial", brief_file="BRIEF.md")
        (self.base / "BRIEF.md").write_bytes(b"\xef\xbb\xbfGoal\r\nShow caf\xc3\xa9.\r\n")
        self.assertIs(self.cli("plan")["brief_file"], True)
        self.answers["challenge/w1"] = trace("challenge")
        self.execute()
        want = "Request: Fix the first label\nTargeted brief, confirmed by the user:\nGoal\nShow caf\u00e9.\n"
        stages = ("read", "write", "review", "challenge", "adjudicate", "repair", "recheck", "rechallenge")
        for stage in stages:
            self.assertIn(want, (self.out / stage / "1/steps.md").read_bytes().decode(), stage)

    def test_confirmed_brief_reaches_every_rung(self):
        self.gated(brief_file="BRIEF.md")
        (self.base / "BRIEF.md").write_text("Goal: x")
        self.answers["write/rung1"] = write("fails")
        self.execute()
        for stage in ("write", "repair2"):
            self.assertIn("confirmed by the user:\nGoal: x\n", (self.out / stage / "1/steps.md").read_text())

    def test_bad_brief_file_stops_before_launch(self):
        path = self.base / "BRIEF.md"
        self.job.update(recipe="quick", brief_file="BRIEF.md")
        run = ("run", "--execute", "--cap-usd", "5")
        self.cli(*run, code=2)
        for data in (b"", b" \r\n", b"x" * 4001, b"\xff", b"a\0b"):
            path.write_bytes(data)
            self.cli(*run, code=2)
        for name in (".", "", None, 3):
            self.job["brief_file"] = name
            self.cli(*run, code=2)
        self.assertFalse(self.out.exists())
        path.write_bytes(b"x" * 4000)
        self.job["brief_file"] = "BRIEF.md"
        self.execute()

    def test_no_brief_changes_nothing(self):
        self.job["recipe"] = "quick"
        self.assertNotIn("brief_file", self.cli("plan"))
        self.execute()
        self.assertNotIn("Targeted brief", (self.out / "write/1/steps.md").read_text())
        self.assertNotIn("draft", json.loads((self.out / "result.json").read_bytes()))

    def draft_check(self, code=0, cap="0.15"):
        self.job.setdefault("brief_file", "BRIEF.md")
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        self.answers.setdefault("check/draft", SCRIPT)
        printed = self.cli("check", "--execute", "--cap-usd", cap, code=code)
        result = json.loads((self.out / "result.json").read_bytes())
        self.assertEqual(result["exit"], code)
        self.assertEqual((self.out / "CHECK.draft.py").exists(), code == 0)
        self.assertEqual(json.loads((self.base / "job.json").read_text()), self.job)
        self.assertEqual(list(self.base.rglob("RAN")), [])
        for folder in ("brief", "read", "write", "builds"):
            self.assertFalse((self.out / folder).exists(), folder)
        return printed, result

    def test_check_plan_is_free(self):
        self.job["brief_file"] = "BRIEF.md"
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        plan = self.cli("check")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (1, 1, 0.15))
        self.assertEqual((plan["recipe"], plan["stages"]["check"]["draft"]["model"]), ("check", "haiku"))
        self.job.update(check_model="sonnet", brief_model="opus", effort="high")
        settings = self.cli("check")["stages"]["check"]["draft"]
        self.assertEqual((settings["model"], settings["effort"], settings["budget_usd"]), ("sonnet", "high", 0.1))
        self.cli("check", "--execute", code=2)
        self.cli("check", "--execute", "--cap-usd", "0.14", code=3)
        for model in ("gpt", "", 3):
            self.job["check_model"] = model
            self.cli("check", code=2)
        self.assertFalse(self.out.exists())

    def test_check_needs_the_confirmed_brief_but_no_check_yet(self):
        self.cli("check", code=2)
        self.job["brief_file"] = "BRIEF.md"
        self.cli("check", code=2)
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        del self.job["check"]
        self.cli("plan", code=2)
        self.cli("run", "--execute", "--cap-usd", "5", code=2)
        self.cli("check")
        self.draft_check()

    def test_brief_needs_no_check_yet(self):
        # The route drafts the brief first and the check from it, so neither draft can ask for a check.
        self.gated()
        del self.job["check"]
        self.cli("plan", code=2)
        self.cli("run", "--execute", "--cap-usd", "5", code=2)
        self.assertEqual(self.cli("brief")["recipe"], "brief")
        self.assertFalse(self.out.exists())
        printed, _ = self.brief()
        self.assertEqual(printed["verdict"], "draft")

    def test_check_writes_one_recorded_draft_and_never_runs_it(self):
        self.job["check_model"] = "sonnet"
        printed, result = self.draft_check()
        self.assertEqual(Path(printed["draft"]), self.out / "CHECK.draft.py")
        self.assertEqual((printed["verdict"], printed["reported_usd"]), ("check_draft", 0.012))
        self.assertIs(printed["compiles"], True)
        self.assertEqual((self.out / "CHECK.draft.py").read_bytes().decode(), SCRIPT)
        self.assertEqual([(c["name"], c["model"], c["cost_usd"]) for c in result["calls"]],
                         [("probe", "sonnet", 0.002), ("draft", "sonnet", 0.01)])
        steps = (self.out / "check/1/steps.md").read_text()
        for text in ("Fix the first label", "confirmed by the user:\n" + CONFIRMED, "importlib", "hyphens", "Must hold",
                     "at least two Keep", "message", "network", "clock", "randomness", "UNDECIDED:"):
            self.assertIn(text, steps)
        self.assertIn("### answer.txt", (self.out / "check/1/packets/draft.md").read_text())
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        for text in ("(CHECK.draft.py)", "Read", "`check`", "has not been run"):
            self.assertIn(text, summary)
        self.cli("check", "--execute", "--cap-usd", "5", code=2)

    def test_check_strips_one_fence_and_reports_compiles(self):
        inner = 'NOTE = """\n```\ninside\n```\n"""\n'
        for i, (reply, want, compiles) in enumerate((
            (f"```python\n{SCRIPT}```\n", SCRIPT, True),
            (f"```\r\n{SCRIPT}\r\n```", SCRIPT, True),
            (f"~~~py\n{SCRIPT}~~~", SCRIPT, True),
            (f"```python\n{inner}```", inner, True),
            (inner, inner, True),
            (f"Here it is:\n```python\n{SCRIPT}```", f"Here it is:\n```python\n{SCRIPT}```\n", False),
            ("x = 1\0", "x = 1\0\n", False),
            ("(" * 5000, "(" * 5000 + "\n", False),
        )):
            with self.subTest(i=i):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["check/draft"] = reply
                printed, _ = self.draft_check()
                self.assertIs(printed["compiles"], compiles)
                self.assertEqual((self.out / "CHECK.draft.py").read_bytes().decode(), want)
                summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
                self.assertEqual("does not compile" in summary, not compiles)

    def test_check_undecided_writes_no_script(self):
        # An annotation such as "UNDECIDED: x" is valid Python, so it must be caught before compile().
        for i, reply in enumerate(("UNDECIDED: rounding", "```\nUNDECIDED: rounding\n```", "UNDECIDED: rounding\nMore.")):
            with self.subTest(reply=reply):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["check/draft"] = reply
                printed, result = self.draft_check(6)
                self.assertEqual((printed["verdict"], printed["draft"]), ("undecided", None))
                self.assertEqual((printed["reported_usd"], result["verdict"]), (0.012, "undecided"))
                self.assertIn("rounding", printed["reason"])
                self.assertIn("rounding", (self.out / "SUMMARY.md").read_text(encoding="utf8"))

    def test_check_undecided_behind_markup_or_in_other_case(self):
        # "# UNDECIDED: x" is a comment, so as a script it would compile and pass everything.
        for i, reply in enumerate((
            "# UNDECIDED: rounding",
            "undecided: rounding",
            "**Undecided:** rounding",
            "`UNDECIDED: rounding`",
            "```python\n\n  ## undecided: rounding\n```",
        )):
            with self.subTest(reply=reply):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["check/draft"] = reply
                printed, _ = self.draft_check(6)
                self.assertEqual((printed["verdict"], printed["draft"]), ("undecided", None))
                self.assertTrue(printed["reason"].startswith("rounding"), printed["reason"])

    def test_check_undecided_counts_on_the_first_line_only(self):
        self.answers["check/draft"] = "# Checks the label.\n# UNDECIDED: nothing\n" + SCRIPT
        printed, _ = self.draft_check()
        self.assertEqual(printed["verdict"], "check_draft")

    def test_check_unknown_cost_is_reserved(self):
        self.answers["cost"] = None
        printed, _ = self.draft_check()
        self.assertEqual((printed["unknown"], printed["reserved_usd"]), (1, 0.1))

    def test_check_failures_leave_no_draft(self):
        clean = self.answers.copy()
        for i, (fault, code) in enumerate((
            ({"limit": "check"}, 11),
            ({"missing": "check"}, 4),
            ({"check/draft": " \n"}, 4),
            ({"check/draft": "```python\n\n```"}, 4),
            ({"check/draft": "```python\n```"}, 4),
            ({"cost": 5}, 3),
        )):
            with self.subTest(fault=fault):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers = {**clean, **fault}  # Built per case: a red case must not leave its fault for the next.
                printed, result = self.draft_check(code)
                self.assertEqual((printed["draft"], result["verdict"]), (None, "stopped"))

    def python_job(self, reply=FUNCTION, **files):
        """An all-Python job. Names hold a hyphen and the two modules import each other."""
        sources = {
            "price-list.py": "import tax\ndef total(rows):\n    return sum(rows) * tax.rate() // 2\n",
            "tax.py": "import importlib\ndef rate():\n    return 2\n"
            "def both():\n    return importlib.import_module('price-list').total([1])\n",
        } | files
        for name, text in sources.items():
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_text(text)
        self.job.update(files=list(sources), brief_file="BRIEF.md")
        self.job.pop("editable", None)
        self.answers["check/draft"] = reply

    def fresh(self, name):
        self.job["output"], self.out = name, self.base / name

    def standalone(self, sources=None, flags=PY[1:]):
        """Run the written draft from a scratch folder that holds only the job's files."""
        with tempfile.TemporaryDirectory(dir=self.base) as folder:
            for name in self.job["files"]:
                path = Path(folder) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text((sources or {}).get(name) or (self.src / name).read_text())
            ran = subprocess.run(
                [sys.executable, *flags, self.out / "CHECK.draft.py"], cwd=folder, capture_output=True, text=True, timeout=30
            )
            self.assertEqual(list(Path(folder).rglob("__pycache__")), [])
        if ran.returncode:
            self.assertEqual(len(ran.stderr.splitlines()), 1, ran.stderr)
        return ran.returncode, ran.stderr

    def steps(self):
        return (self.out / "check/1/steps.md").read_text()

    def test_check_asks_for_one_function_when_every_file_is_python(self):
        self.python_job()
        plan = self.cli_check_plan()
        printed, result = self.draft_check()
        steps = self.steps()
        for text in ("Write a Python function check(m).", "the file name without .py", "with a short message on every assert",
                     "exactly one line: UNDECIDED: and what is missing", "starts with def check(m): with no prose and no code fence",
                     "Request: Fix the first label", "confirmed by the user:\n" + CONFIRMED):
            self.assertIn(text, steps)
        for text in ("importlib", "complete Python script", "sys.path"):
            self.assertNotIn(text, steps)
        self.assertEqual((printed["verdict"], printed["compiles"], printed["warnings"]), ("check_draft", True, []))
        self.assertIn("\n" + FUNCTION, (self.out / "CHECK.draft.py").read_text())
        self.fresh("script")
        self.job["check_form"] = "script"
        self.assertEqual(self.cli_check_plan(), plan | {"output": "script"})
        self.answers["check/draft"] = SCRIPT
        self.assertEqual(self.draft_check()[1].keys(), result.keys())

    def cli_check_plan(self):
        (self.base / "BRIEF.md").write_text(CONFIRMED)
        return self.cli("check")

    def test_function_draft_runs_alone_and_exits_0_or_1(self):
        self.python_job()
        self.draft_check()
        self.assertEqual(self.standalone(), (0, ""))
        self.assertEqual(self.standalone(flags=[])[0], 0)
        good = (self.src / "price-list.py").read_text()
        for broken, want in (
            (good.replace("sum(rows)", "len(rows)"), "Must hold: the total adds up"),
            (good.replace("sum(rows)", "rows.nope"), "AttributeError"),
            (good + "def (:\n", "cannot load price-list.py: SyntaxError"),
            (good + "raise SystemExit(2)\n", "SystemExit"),
            (good + "import no_such_module\n", "no_such_module"),
        ):
            with self.subTest(want=want):
                code, line = self.standalone({"price-list.py": broken})
                self.assertEqual(code, 1)
                self.assertIn(want, line)
        code, line = self.standalone(flags=["-O"])  # -O drops every assert, so a pass would mean nothing.
        self.assertEqual(code, 1)
        self.assertIn("-O", line)

    def test_function_draft_never_exits_2_or_passes_on_an_early_exit(self):
        for code in (0, 2):
            self.fresh(f"out{code}")
            self.python_job(f"def check(m):\n    raise SystemExit({code})")
            self.draft_check()
            self.assertEqual(self.standalone()[0], 1)

    def test_function_draft_loads_modules_that_import_each_other_in_any_order(self):
        # Python itself loads this pair only from second.py, and both names must stay one module each.
        files = {
            "first.py": "from second import base\ndef top():\n    return base() + 1\n",
            "second.py": "class Bad(Exception):\n    pass\ndef base():\n    return 1\nfrom first import top\n"
            "def fail():\n    raise Bad\n",
        }
        reply = (
            "def check(m):\n    assert m['first'].top() == 2, 'top'\n    assert m['second'].top is m['first'].top, 'one copy'\n"
            "    assert m['first'].base is m['second'].base, 'one copy'\n    assert m['tax'].both() == 1, 'both'"
        )
        self.python_job(reply, **files)
        for i in range(2):
            with self.subTest(i=i):
                self.fresh(f"out{i}")
                self.job["files"].reverse()
                self.draft_check()
                self.assertEqual(self.standalone(), (0, ""))
                self.assertEqual(self.standalone({"first.py": files["first.py"].replace("+ 1", "+ 2")})[0], 1)

    def test_function_draft_loads_folders_and_names_shared_with_the_library(self):
        files = {
            "pkg/one.py": "from .two import two\ndef three():\n    return two() + 1\n",
            "pkg/two.py": "def two():\n    return 2\n",
            "app/main.py": "import helper\nimport pkg.one\nimport queue\ndef go():\n"
            "    return helper.four, pkg.one.three(), queue.mine\n",
            "app/helper.py": "def four():\n    return 4\n",
            "queue.py": "mine = True\n",
        }
        reply = "def check(m):\n    assert m['main'].go() == (m['helper'].four, 3, True), 'go'\n    assert m['queue'].mine, 'mine'"
        self.python_job(reply, **files)
        for i in range(2):
            with self.subTest(i=i):
                self.fresh(f"out{i}")
                self.job["files"].reverse()
                self.draft_check()
                self.assertEqual(self.standalone(), (0, ""))
                self.assertEqual(self.standalone({"pkg/two.py": "def two():\n    return 5\n"})[0], 1)

    def test_function_reply_may_be_fenced_or_undecided(self):
        self.python_job(f"```python\n{FUNCTION}```")
        printed, _ = self.draft_check()
        self.assertIs(printed["compiles"], True)
        self.assertNotIn("```", (self.out / "CHECK.draft.py").read_text())
        self.assertEqual(self.standalone(), (0, ""))
        self.fresh("out2")
        self.answers["check/draft"] = "UNDECIDED: rounding"
        printed, _ = self.draft_check(6)
        self.assertEqual((printed["verdict"], printed["draft"], printed["reason"]), ("undecided", None, "rounding"))
        self.assertIn("def check(m)", self.steps())

    def test_unusable_function_reply_is_kept_with_a_warning_and_cannot_pass(self):
        for i, reply in enumerate((
            "Here it is:\n" + FUNCTION,
            "# Nothing to check.",
            "def check(m, extra):\n    pass",
            "def check(m):\n    assert (",
            FUNCTION + "check(m)",
            FUNCTION + "print(m)\\",
        )):
            with self.subTest(reply=reply):
                self.fresh(f"out{i}")
                self.python_job(reply)
                printed, _ = self.draft_check()
                self.assertEqual((printed["verdict"], printed["compiles"]), ("check_draft", False))
                self.assertTrue(printed["warnings"])
                self.assertIn("Warning", (self.out / "SUMMARY.md").read_text(encoding="utf8"))
                self.assertIn(reply, (self.out / "CHECK.draft.py").read_text())
                ran = subprocess.run([*PY, self.out / "CHECK.draft.py"], cwd=self.src, capture_output=True, timeout=30)
                self.assertEqual(ran.returncode, 1)

    def test_check_form_follows_the_files_unless_the_job_forces_it(self):
        self.python_job()
        self.job["files"].append("answer.txt")
        self.draft_check()
        self.assertIn("Return only one complete Python script", self.steps())
        self.assertNotIn("check(m)", self.steps())
        self.fresh("out2")
        self.job["check_form"] = "function"
        self.cli("check", code=2)
        self.assertIn("answer.txt", self.stderr)
        self.assertIn("check_form", self.stderr)
        self.job["files"].pop()
        self.answers["check/draft"] = FUNCTION
        self.draft_check()
        self.assertIn("function check(m)", self.steps())
        self.fresh("out3")
        for value in ("other", "", None, True, []):
            self.job["check_form"] = value
            self.cli("check", code=2)
            self.assertIn("check_form must be", self.stderr)
        self.job["check_form"] = "script"
        self.answers["check/draft"] = SCRIPT
        self.draft_check()
        self.assertIn("Return only one complete Python script", self.steps())
        self.assertEqual((self.out / "CHECK.draft.py").read_text(), SCRIPT)

    def test_two_files_with_one_module_name_keep_the_script_form(self):
        self.python_job(SCRIPT, **{"old/tax.py": "x = 1\n"})
        self.draft_check()
        self.assertIn("Return only one complete Python script", self.steps())
        self.fresh("out2")
        self.job["check_form"] = "function"
        self.cli("check", code=2)
        self.assertIn("same module name", self.stderr)

    def unconfirmed(self, text, **job):
        self.job.update(recipe="quick", brief_file="BRIEF.md", **job)
        (self.base / "BRIEF.md").write_bytes(text.encode())

    def test_guess_marks_stop_every_command_before_launch(self):
        first = "- " + "long " * 20 + "guess?"
        self.unconfirmed(f"## Goal\nIt reads ok.\n{first}\n- Another?\n")
        paid = ("--execute", "--cap-usd", "5")
        for args in (("check",), ("check", *paid), ("plan",), ("run",), ("run", *paid)):
            with self.subTest(args=args):
                self.assertEqual(self.cli(*args, code=2), {})
                self.assertIn("2 unconfirmed lines", self.stderr)
                self.assertIn(f'"{first[:80]}"', self.stderr)
                self.assertNotIn(first[:81], self.stderr)
                for text in ("correct or confirm each line", "remove its question mark", "allow_unconfirmed_brief"):
                    self.assertIn(text, self.stderr)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.base / "launched").exists())
        self.job["allow_unconfirmed_brief"] = False
        self.cli("plan", code=2)
        self.assertIn("2 unconfirmed lines", self.stderr)

    def test_guess_marks_are_found_behind_trailing_markup(self):
        for line in ("**Guess?**", "`Guess?`", "_Guess?_", "Guess? ", "**`Guess?`** \t", "Guess? ** _", "Guess?\r", "?"):
            with self.subTest(line=line):
                self.unconfirmed(f"Goal\n{line}\nLast.")
                self.cli("plan", code=2)
                self.assertIn("1 unconfirmed line:", self.stderr)

    def test_guess_marks_are_found_behind_closing_punctuation(self):
        for line in ("(Guess?)", 'It says "guess?"', "[Guess?]", "Guess?'", "Guess\uff1f", "**(Guess?)**"):
            with self.subTest(line=line):
                self.unconfirmed(f"Goal\n{line}\nLast.")
                self.cli("plan", code=2)
                self.assertIn("1 unconfirmed line:", self.stderr)

    def test_a_question_mark_inside_a_line_is_not_a_guess(self):
        self.unconfirmed("Is it ok? Yes.\n- The pattern `a?b` stays.\n- `x?` is kept.\n**Why?** Because.")
        self.job["allow_unconfirmed_brief"] = True
        plan = self.cli("plan")
        self.assertNotIn("unconfirmed_brief_lines", plan)
        del self.job["allow_unconfirmed_brief"]
        self.assertEqual(self.cli("plan"), plan)
        self.assertNotIn("unconfirmed_brief_lines", self.execute())

    def test_allowed_guess_marks_are_counted_in_plan_and_result(self):
        self.unconfirmed("Goal?\n- Another?", allow_unconfirmed_brief=True)
        for command in ("plan", "check"):
            self.assertEqual(self.cli(command)["unconfirmed_brief_lines"], 2)
        self.assertEqual(self.execute()["unconfirmed_brief_lines"], 2)
        self.assertTrue((self.base / "launched").exists())
        steps = (self.out / "write/1/steps.md").read_text()
        self.assertIn('NOT confirmed these lines of it: ["Goal?", "- Another?"]', steps)
        self.assertIn("The brief:\nGoal?\n- Another?\n", steps)
        self.job["output"] = "out2"
        self.answers["check/draft"] = SCRIPT
        self.cli("check", "--execute", "--cap-usd", "0.15")
        result = json.loads((self.base / "out2/result.json").read_bytes())
        self.assertEqual(result["unconfirmed_brief_lines"], 2)

    def test_allow_unconfirmed_brief_needs_a_boolean(self):
        for text in ("Goal?", "Goal."):
            for value in ("true", 1, 0, None, []):
                with self.subTest(text=text, value=value):
                    self.unconfirmed(text, allow_unconfirmed_brief=value)
                    self.cli("plan", code=2)
                    self.assertIn("allow_unconfirmed_brief must be true or false", self.stderr)

    def test_allow_unconfirmed_brief_without_a_brief_changes_nothing(self):
        self.job["recipe"] = "quick"
        plan = self.cli("plan")
        self.job["allow_unconfirmed_brief"] = True
        self.assertEqual(self.cli("plan"), plan)
        self.assertNotIn("unconfirmed_brief_lines", self.execute())

    def test_brief_says_how_many_lines_need_an_answer(self):
        for i, (draft, want) in enumerate((
            (DRAFT, "1 line ends with a question mark"),
            (DRAFT + "\n- **More?**", "2 lines end with a question mark"),
            (CONFIRMED, "0 lines end with a question mark"),
        )):
            with self.subTest(want=want):
                self.job["output"] = f"out{i}"
                self.out = self.base / f"out{i}"
                self.answers["brief/draft"] = draft
                printed, _ = self.brief()
                summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
                for text in (printed["reason"], summary):
                    self.assertIn(want, text)
                    (self.assertNotIn if want.startswith("0") else self.assertIn)("corrected or confirmed before the brief can be used", text)

    def test_brief_ignores_marks_in_an_older_brief_file(self):
        self.unconfirmed("Goal?")
        self.brief()

    def test_check_model_changes_nothing_else(self):
        self.job["recipe"] = "quick"
        plan = self.cli("plan")
        self.job["check_model"] = "sonnet"
        self.assertEqual(self.cli("plan"), plan)
        self.assertNotIn("compiles", self.execute())

    def stopped(self, stage, code=11, out="out", **job):
        """A first run that stops at a usage limit in one stage. The launches after it are counted."""
        self.job.update(job)
        log = "from pathlib import Path\nwith Path(__file__).with_name('launches').open('a') as f:\n"
        (self.base / "stub.py").write_text(log + "    f.write(Path.cwd().parent.name + ' ')\n" + STUB)
        self.answers["limit"] = stage
        self.job["output"], self.out = out, self.base / out
        result = self.execute(code)
        self.answers.pop("limit")
        self.job["output"], self.out = "again", self.base / "again"
        (self.base / "launches").unlink()
        return result

    def launches(self):
        path = self.base / "launches"
        return path.read_text().split() if path.exists() else []

    def resume(self, code=0, cap="5", prior="out"):
        self.cli("run", "--execute", "--cap-usd", cap, "--reuse", prior, code=code)
        return json.loads((self.out / "result.json").read_bytes())

    def test_reuse_pays_only_for_the_unfinished_stages(self):
        first = self.stopped("review")
        self.assertEqual(first["reported_usd"], 0.024)
        full = self.cli("plan")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([(s["stage"], s["names"]) for s in plan["reuse"]["stages"]], [("read", ["reader"]), ("write", ["w1"])])
        self.assertEqual((full["ceiling_usd"], plan["ceiling_usd"], plan["reuse"]["full_ceiling_usd"]), (0.75, 0.6, 0.75))    # the writer heard the check, so it may be paid again
        self.assertEqual((plan["agents"], plan["probes"]), (4, 4))
        self.assertEqual(plan["reuse"]["pays_from"]["stage"], "review")
        self.assertFalse(self.out.exists())
        self.cli("run", "--execute", "--cap-usd", "0.59", "--reuse", "out", code=3)
        before = {p: p.read_bytes() for p in (self.base / "out").rglob("*") if p.is_file()}
        self.answers["write/w1"] = write("a second call would answer this")
        result = self.resume(cap="0.6")
        self.assertEqual(self.launches(), ["review"])
        self.assertEqual({p: p.read_bytes() for p in (self.base / "out").rglob("*") if p.is_file()}, before)
        self.assertIn(b"+ok", (self.out / "selected.patch").read_bytes())
        self.assertEqual([(c["stage"], c["name"]) for c in result["calls"]], [("review", "probe"), ("review", "w1")])
        self.assertEqual((result["reported_usd"], result["input_tokens"], result["output_tokens"]), (0.012, 150, 20))
        self.assertEqual((result["reuse"]["from"], result["reuse"]["original_usd"]), ("out", 0.024))
        marks = {s["stage"]: s.get("reused") for s in result["stages"] if s.get("batch")}
        self.assertEqual(marks, {"read": True, "write": True, "review": None})
        for stage in ("read", "write"):
            self.assertEqual(json.loads((self.out / stage / "1/reused.json").read_bytes())["from"], "out")
        summary = (self.out / "SUMMARY.md").read_text(encoding="utf8")
        self.assertIn("| Write | w1 | Reused |", summary)
        self.assertIn("US$0.024000", summary)

    def test_reuse_after_a_kill_needs_no_result_file(self):
        self.stopped("review")
        (self.base / "out/result.json").unlink()
        (self.base / "out/SUMMARY.md").unlink()
        self.resume()
        self.assertEqual(self.launches(), ["review"])

    def test_without_the_flag_nothing_is_reused(self):
        self.stopped("review")
        result = self.execute()
        self.assertEqual(self.launches(), ["read", "write", "review"])
        self.assertNotIn("reuse", result)
        self.assertNotIn("reuse", json.loads((self.out / "plan.json").read_bytes()))

    def test_reuse_chains_and_reports_each_cost_once(self):
        self.assertEqual(self.stopped("write")["reported_usd"], 0.012)
        # The middle run pays for its own writer before it stops, at a price no other call has.
        self.answers.update(limit="review", cost=0.02)
        self.assertEqual(self.resume(11)["reported_usd"], 0.022)
        self.assertEqual(self.launches(), ["write", "review"])
        del self.answers["limit"], self.answers["cost"]
        self.job["output"], self.out = "third", self.base / "third"
        (self.base / "launches").unlink()
        result = self.resume(prior="again")
        self.assertEqual(self.launches(), ["review"])
        # 0.012 from the first run and 0.022 from the second: neither lost, neither counted twice.
        self.assertEqual((result["reported_usd"], result["reuse"]["original_usd"]), (0.012, 0.034))

    def test_changed_inputs_are_never_reused(self):
        (self.base / "BRIEF.md").write_text("Goal: x")
        self.stopped("review", brief_file="BRIEF.md")
        base = json.dumps(self.job)
        everything, later = ["read", "write", "review"], ["write", "review"]
        for i, (job, want) in enumerate((
            ({"request": "Fix label one"}, everything),
            ({"model": "sonnet"}, everything),
            ({"effort": "high"}, everything),
            ({"recipe": "adversarial"}, [*everything, "challenge"]),
            ({"files": ["locked.txt", "answer.txt"]}, everything),
            ({"editable": ["answer.txt", "locked.txt"]}, everything),
            ({"stages": {"write": {"model": "sonnet"}}}, later),
            ({"stages": {"write": {"effort": "high"}}}, later),
            ({"stages": {"write": {"instruction": "Be brief."}}}, later),
            ({"budget_usd": 0.2, "jobs": 1}, ["review"]),
            ({"brief_file": "BRIEF2.md"}, everything),
        )):
            with self.subTest(job=job):
                (self.base / "BRIEF2.md").write_text("Goal: y")
                self.job = json.loads(base) | job | {"output": f"r{i}"}
                self.out = self.base / f"r{i}"
                (self.base / "launches").unlink(missing_ok=True)
                plan = self.cli("plan", "--reuse", "out")
                reused = [s["stage"] for s in plan["reuse"]["stages"]]
                self.assertEqual(reused, [s for s in ("read", "write") if s not in want])
                self.assertIn("why", plan["reuse"]["pays_from"])
                self.resume(cap=str(plan["ceiling_usd"]))
                self.assertEqual(self.launches(), want)

    def test_line_ending_change_is_a_changed_file(self):
        # The numbered packet looks the same for both endings, so the prompt alone cannot show this.
        self.stopped("review")
        (self.src / "locked.txt").write_bytes(b"read only\n")
        self.assertEqual(self.cli("plan", "--reuse", "out")["reuse"]["stages"], [])
        result = self.resume()
        self.assertEqual(self.launches(), ["read", "write", "review"])
        self.assertEqual(result["reuse"]["stages"], [])

    def test_unfinished_or_damaged_stages_are_paid_again(self):
        def edit(path, old, new):
            path.write_text(path.read_text().replace(old, new))

        self.stopped("review")
        answers = self.base / "out/write/1/answers"
        kept = {p: p.read_bytes() for p in answers.iterdir()}
        for i, damage in enumerate((
            lambda: (answers / "results.jsonl").unlink(),
            lambda: (answers / "probes.jsonl").unlink(),
            lambda: (answers / "w1.answer.md").unlink(),
            lambda: edit(answers / "results.jsonl", '"ok": true', '"ok": false'),
            lambda: edit(answers / "results.jsonl", '"ok": true', '"answer_bytes": 3, "ok": true'),
            lambda: (answers / "w1.answer.md").write_text("not json"),
            lambda: edit(answers / "w1.answer.md", '"line": 1', '"line": 9'),
            lambda: edit(answers.parent / "steps.md", "Request", "request"),
        )):
            with self.subTest(i=i):
                for path, raw in kept.items():
                    path.write_bytes(raw)
                damage()
                self.job["output"], self.out = f"d{i}", self.base / f"d{i}"
                (self.base / "launches").unlink(missing_ok=True)
                self.assertEqual([s["stage"] for s in self.cli("plan", "--reuse", "out")["reuse"]["stages"]], ["read"])
                self.resume()
                self.assertEqual(self.launches(), ["write", "review"])

    def test_reuse_in_a_contest_keeps_finished_batches(self):
        self.stopped("contest", recipe="contest", adversarial=True, writers=[{}, {"model": "sonnet"}])
        full = self.cli("plan")["ceiling_usd"]
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read", "write", "write", "review", "challenge"])
        # Which writers get a review depends on the local checks, so only the first two stages lower the ceiling.
        self.assertEqual([s["depends_on_checks"] for s in plan["reuse"]["stages"]], [False] * 3 + [True] * 2)
        self.assertAlmostEqual(full - plan["ceiling_usd"], 0.45)
        self.assertAlmostEqual(full - plan["reuse"]["ceiling_if_checks_repeat_usd"], 0.95)
        self.resume()
        self.assertEqual(self.launches(), ["contest"])

    def test_reuse_drops_later_stages_when_the_check_changes(self):
        self.stopped("contest", recipe="contest")
        (self.base / "check.py").write_text(CHECK.replace("('ok','okay')", "('okay',)"))
        plan = self.cli("plan", "--reuse", "out")
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["review"], "w2"))

    def test_reuse_climbs_a_ladder_from_the_stopped_rung(self):
        self.gated()
        self.answers["write/rung1"] = "not json"
        self.answers["repair2/rung2"] = write("fails")
        self.stopped("repair3")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([r["ceiling_usd"] for r in plan["ladder"]], [0, 0.15, 0.15])
        self.assertEqual((plan["ceiling_usd"], plan["reuse"]["ceiling_if_checks_repeat_usd"]), (0.3, 0.15))
        result = self.resume()
        self.assertEqual(self.launches(), ["repair3"])
        self.assertEqual([r.get("reused") for r in result["ladder"]], [True, True, None])
        self.assertEqual([r["reported_usd"] for r in result["ladder"]], [0, 0, 0.012])

    def test_reuse_pays_again_for_an_unusable_challenge_only(self):
        self.answers["challenge/w1"] = trace("clear", "absent")
        self.stopped("none", 4, recipe="adversarial")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read", "write", "review"])
        self.answers["challenge/w1"] = trace("clear")
        self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual(self.launches(), ["challenge"])

    def test_reuse_of_everything_is_free(self):
        self.stopped("none", 0, recipe="quick")
        self.assertEqual(self.cli("plan", "--reuse", "out")["ceiling_usd"], 0)
        result = self.resume(cap="0.01")
        self.assertEqual((self.launches(), result["calls"], result["verdict"]), ([], [], "fix"))

    def test_planned_reuse_that_fails_stops_before_paying(self):
        self.stopped("review")
        (self.base / "pack.py").write_text(PACK.replace('body += "### "', 'body += "#### "'))
        result = self.resume(4)
        self.assertEqual((self.launches(), result["calls"]), ([], []))
        self.assertIn("planned reuse of read", result["reason"])

    def outcome(self, result):
        """What a run concluded, without its costs or reuse marks."""
        keys = ("verdict", "exit", "reason", "selected", "patch", "candidates")
        stages = [(s["stage"], s.get("names", s.get("name")), s.get("exit") or 0) for s in result["stages"]]
        return {k: result[k] for k in keys} | {"stages": stages}

    def reader_unchanged(self, **job):
        self.job.update(check=PY + ["-c", "pass"], **job)
        self.answers["read/reader"] = dict(APPROVE, reason="already met")
        self.answers["review/reader"] = APPROVE
        self.answers["challenge/reader"] = trace("clear", "bad")

    def test_reuse_after_reader_unchanged_and_passing_check(self):
        """A resumed run ends like an uninterrupted one and pays only for the stopped stage."""
        for recipe, stop, kept, ceilings in (
            ("review", "review", ["read"], (0.6, 0.45)),
            ("adversarial", "challenge", ["read", "review"], (1.2, 0.9)),
        ):
            with self.subTest(recipe=recipe):
                self.reader_unchanged(recipe=recipe, output=recipe + "-whole")
                self.out = self.base / self.job["output"]
                whole = self.execute()
                self.assertEqual((whole["verdict"], whole["selected"]), ("unchanged", "reader"))
                self.stopped(stop, out=recipe)
                self.job["output"], self.out = recipe + "-again", self.base / (recipe + "-again")
                plan = self.cli("plan", "--reuse", recipe)
                self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], kept)
                self.assertEqual(plan["reuse"]["pays_from"]["stage"], stop)
                # The cap still covers a writer and its review, in case the check fails this time.
                self.assertEqual((plan["ceiling_usd"], plan["reuse"]["ceiling_if_checks_repeat_usd"]), ceilings)
                result = self.resume(cap=str(plan["ceiling_usd"]), prior=recipe)
                self.assertEqual(self.launches(), [stop])
                self.assertEqual(self.outcome(result), self.outcome(whole))
                self.assertEqual(result["reported_usd"], 0.012)
                shown = self.packet(stop, "reader")
                self.out = self.base / f"{recipe}-whole"
                self.assertEqual(shown, self.packet(stop, "reader"))

    def test_reuse_keeps_a_rejected_reader_and_its_repair(self):
        self.reader_unchanged()
        self.answers["review/reader"] = dict(APPROVE, status="fix", reason="line 1 is still bad")
        self.stopped("recheck")
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read", "review", "repair"])
        self.assertEqual([s["depends_on_checks"] for s in plan["reuse"]["stages"]], [False, True, True])
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["recheck"], "retry"))

    def test_reuse_pays_a_writer_when_the_free_check_starts_to_fail(self):
        self.reader_unchanged(recipe="adversarial")
        self.stopped("challenge")
        self.job["check"] = PY + [str(self.base / "check.py")]
        plan = self.cli("plan", "--reuse", "out")
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["write", "review", "challenge"], "w1"))
        self.assertIn("exited 1 on the untouched files", json.dumps(self.packet("review", "w1")))

    def test_reuse_reviews_the_reader_when_the_free_check_starts_to_pass(self):
        """The finished writer and its review are not evidence for the reader's own verdict."""
        self.stopped("challenge", recipe="adversarial")
        self.reader_unchanged()
        self.answers["read/reader"] = APPROVE
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual(
            [(s["stage"], s["depends_on_checks"]) for s in plan["reuse"]["stages"]],
            [("read", False), ("write", True), ("review", True)],
        )
        result = self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual((self.launches(), result["selected"]), (["review", "challenge"], "reader"))

    def test_reuse_never_keeps_a_writer_told_another_check_outcome(self):
        self.stopped("review")
        path = self.base / "check.py"
        path.write_text(path.read_text().replace("else 1)", "else 3)"))
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual(plan["ceiling_usd"], 0.6)          # the plan already allows for paying the writer again
        result = self.resume(cap="0.6")
        self.assertEqual((self.launches(), result["selected"]), (["write", "review"], "w1"))
        self.assertIn("exited 3 on the untouched files", json.dumps(self.packet("write", "w1")))

    def test_reuse_pays_again_when_the_writer_never_heard_the_verdict(self):
        self.stopped("review")
        path = self.base / "out/write/1/packets/w1.md"
        text = path.read_text()
        verdict = ', "reader_verdict": "unchanged, but the check exited 1 on the untouched files"'
        self.assertIn(verdict, text)
        path.write_bytes(text.replace(verdict, "").encode())
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["read"])
        self.assertIn("reader", plan["reuse"]["pays_from"]["why"])
        self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual(self.launches(), ["write", "review"])

    def test_reuse_without_a_reader(self):
        self.stopped("review", stages={"read": False})
        plan = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in plan["reuse"]["stages"]], ["write"])
        self.resume(cap=str(plan["ceiling_usd"]))
        self.assertEqual(self.launches(), ["review"])

    def test_reuse_needs_an_earlier_output(self):
        for prior in ("absent", "src"):
            self.cli("plan", "--reuse", prior, code=2)
            self.cli("run", "--execute", "--cap-usd", "5", "--reuse", prior, code=2)
        (self.base / "bad").mkdir()
        (self.base / "bad/plan.json").write_text("[]")
        self.cli("plan", "--reuse", "bad", code=2)
        self.cli("brief", "--reuse", "bad", code=2)
        self.assertIn("plan and run only", self.stderr)
        self.assertFalse(self.out.exists())

    # Pairs: two calls for a small, targeted job, and the packet Prefetch built for it.

    def test_build_review_is_one_builder_and_one_reviewer(self):
        self.job.update(recipe="build-review", stages={"review": {"model": "opus", "budget_usd": 0.2}})
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["probes"], plan["ceiling_usd"]), (2, 2, 0.4))
        result = self.execute()
        self.assertEqual(result["selected"], "w1")
        self.assertEqual([c["stage"] for c in result["calls"] if c["name"] != "probe"], ["write", "review"])

    def test_a_rejected_build_stops_with_the_reviewers_reason(self):
        self.job.update(recipe="build-review")
        self.answers["review/w1"] = {"status": "fix", "edits": [], "reason": "The last label is still wrong"}
        result = self.execute(code=6)
        self.assertIn("The last label is still wrong", result["reason"])
        self.assertFalse((self.out / "repair").exists())

    def test_a_build_that_fails_its_check_is_not_sent_to_the_reviewer(self):
        self.job.update(recipe="build-review")
        self.answers["write/w1"] = write("wrong")
        result = self.execute(code=6)
        self.assertIn("check exit 1", result["reason"])
        self.assertFalse((self.out / "review").exists())

    def test_read_write_is_one_reader_and_one_writer(self):
        self.job.update(recipe="read-write")
        self.answers["read/reader"] = {"status": "fix", "edits": [], "reason": "Line 1 must read ok"}
        plan = self.cli("plan")
        self.assertEqual((plan["agents"], plan["ceiling_usd"]), (2, 0.3))
        result = self.execute()
        self.assertEqual([c["stage"] for c in result["calls"] if c["name"] != "probe"], ["read", "write"])
        self.assertIn("Line 1 must read ok", (self.out / "write/1/packets/w1.md").read_text())

    def test_read_write_with_nothing_to_do_calls_no_writer(self):
        self.job.update(recipe="read-write", check=PY + ["-c", "pass"])
        result = self.execute()
        self.assertEqual((result["verdict"], result["selected"]), ("unchanged", "reader"))
        self.assertFalse((self.out / "write").exists())

    def test_pairs_take_no_stage_they_do_not_have(self):
        for recipe, stage in (("build-review", "read"), ("build-review", "repair"), ("read-write", "review")):
            self.job.update(recipe=recipe, stages={stage: {"model": "opus"}})
            self.cli("plan", code=2)
            self.assertIn("unknown or unused stage", self.stderr)

    def test_every_stage_sees_the_prefetched_context(self):
        self.job.update(recipe="build-review", context="PREFETCH.md")
        (self.base / "PREFETCH.md").write_bytes("# Context packet\r\ndesk.py calls label() h\u00e9re\r\n".encode())
        self.assertTrue(self.cli("plan")["context"])
        self.execute()
        for packet in ("write/1/packets/w1.md", "review/1/packets/w1.md"):
            text = (self.out / packet).read_text(encoding="utf-8")
            self.assertIn("desk.py calls label() h\u00e9re", text)
            self.assertLess(text.index("ORIGINAL FILES"), text.index("PREFETCHED CONTEXT"))

    def test_a_context_that_cannot_be_used_is_refused_before_any_spend(self):
        self.job.update(recipe="build-review", context="PREFETCH.md")
        for raw, why in ((None, "context does not exist"), (b"", "context is empty"), (b"\xff\xfe\x00", "context is empty or not UTF-8"), (b"x" * 300_001, "context is over 300,000 bytes")):
            if raw is not None:
                (self.base / "PREFETCH.md").write_bytes(raw)
            self.cli("run", "--execute", "--cap-usd", "5", code=2)
            self.assertIn(why, self.stderr)
        self.assertFalse((self.base / "launched").exists())

    def test_a_changed_context_is_never_reused(self):
        self.job.update(recipe="build-review", context="PREFETCH.md")
        (self.base / "PREFETCH.md").write_text("one")
        self.answers["limit"] = "review"
        self.execute(code=11)
        self.answers.pop("limit")
        self.job["output"] = "again"
        same = self.cli("plan", "--reuse", "out")
        self.assertEqual([s["stage"] for s in same["reuse"]["stages"]], ["write"])
        (self.base / "PREFETCH.md").write_text("two")
        other = self.cli("plan", "--reuse", "out")
        self.assertEqual(other["reuse"]["stages"], [])


if __name__ == "__main__":
    unittest.main()
