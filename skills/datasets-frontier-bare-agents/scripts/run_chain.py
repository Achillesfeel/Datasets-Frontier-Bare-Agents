"""Run a chain of bare one-shot agents over a set of files, four tiers deep, with a script check between tiers.

  w1  readers (a cheap model): each reads one slice of files through one lens and hands back PICK lines.
      A script confirms every pick's words on its line, and throws the rest out.
  w2  writers: one for each slice. They judge the picks and write EDIT blocks. A script keeps an edit only
      when its `before` text is in the file exactly once.
  w3  reviewers: one for each lens and workflow. They accept, amend or reject every edit.
  w4  deciders: one for each workflow. They hand back the edits to make, checked the same way, and a report.
  apply  writes the deciders' edits into a target folder, and a report of what went in.

Every agent is started through run_oneshot.py in this folder: no tools, no skills, one packet in, one answer out.
Effort is low unless the config says otherwise.

Usage:
  python run_chain.py dry   CONFIG                  list the slices, the agents and the most it can cost; start nothing
  python run_chain.py run   CONFIG [w1|w2|w3|w4]    every stage from the one named on (default w1)
  python run_chain.py apply CONFIG --target FOLDER  put the deciders' edits into FOLDER

Examples:
  python run_chain.py run chain.json --cap-usd 6
  python run_chain.py run chain.json w3 --live-index .prefetch/live --bridge Datasets-Frontier-Prefetch/skills/datasets-frontier-prefetch/scripts/bridge.py
Where Python is installed as python3:
  python3 run_chain.py run chain.json --cap-usd 6
  python3 run_chain.py run chain.json w3 --live-index .prefetch/live --bridge Datasets-Frontier-Prefetch/skills/datasets-frontier-prefetch/scripts/bridge.py

The config is one JSON file. Paths in it are relative to the config file's folder.
  {"source_root": "plugins",
   "workflows": [{"name": "A", "files": ["a/SKILL.md", "a/references"]},
                 {"name": "B", "slices": [["b/SKILL.md"], ["b/references/*.md"]]}],
   "rules_file": "RULES.md",
   "tiers": {"readers":   {"model": "haiku",  "lenses": 2, "jobs": 6, "budget_usd": 0.25},
             "writers":   {"model": "sonnet", "jobs": 5, "budget_usd": 0.8},
             "reviewers": {"model": "opus",   "lenses": 2, "jobs": 3, "budget_usd": 2.5},
             "deciders":  {"model": "fable",  "jobs": 3, "budget_usd": 6, "effort": "medium"}},
   "output": "chain-out",
   "target": "worktree",
   "editable": [".md"]}
A workflow gives "files" (one slice) or "slices" (a list of lists); each entry is a file, a folder (every file
under it) or a glob. Lenses: 1 reads for the rules; 2 adds a reader (or reviewer) for a second lens. "effort"
may be set for the whole chain or for one tier. "target" and "editable" are optional; only files ending in an
"editable" suffix (default .md) are edited, and the rest are left to NOTE lines.

The cap includes each tier's agents times its budget and one launcher overhead per running tier.
The built-in launcher includes a mandatory load probe. Only custom launchers can set --launcher-overhead-usd.
Over --cap-usd (default 5)
nothing starts, unless --over-cap-ok is given. Only the stages that will run are counted.

The pick check: by default the script looks for the pick's words on its line (or within three lines of it).
With --live-index and --bridge, each pick goes to `bridge.py INDEX confirm PATH LINE "words"` instead; the live
directory must hold the source root's files at the same relative paths. The bridge's `call` is imported once and
every pick asked in this process; a bridge that cannot be imported safely runs as one process a pick.
A pick the bridge fails on (the holder refuses or is busy, the bridge crashes or gives no verdict, or it takes over
120 s) is dropped
and counted with its reason in the summary and in w1/bridge_failures.json; the run goes on.

Exit codes: 0 done; 1 apply left one or more edits out; 2 bad usage or config; 3 over the cap, nothing started;
4 no successful answers, failed launcher or incomplete deciders; 5 the live index is not live;
6 the chain ran to its end and final/ is written, but one or more readers, writers or reviewers failed.
A workflow whose writers produced no edits starts no reviewer and no decider.
Results go in the output folder: w1..w4 (packets, answers, launch.log, picks.json, edits.json) and final/
(SUMMARY.md, <workflow>-edits.json, <workflow>-FINAL.md, APPLY.md with the newest report first, and
  applied.json, the record that lets a repeated apply leave alone the edits that are already in).
"""
import argparse
import ast
import contextlib
from decimal import Decimal
import fnmatch
import hashlib
import importlib.util
import inspect
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from bare import ONESHOT_PROBE_USD  # noqa: E402
STAGES = ["w1", "w2", "w3", "w4"]
TIER_OF = {"w1": "readers", "w2": "writers", "w3": "reviewers", "w4": "deciders"}
OK_EXITS = (0, 10)          # run_oneshot.py: 0 all answered, 10 at least one agent failed (the chain goes on)

STEPS = ("The text after these steps is one packet. It holds a TASK, the RULES, and then FILES or EDITS.\n"
         "Do exactly what the TASK says. Hand back only what it asks for, in the format it gives.\n"
         "No preamble, no closing remarks, no questions: nobody can answer you.\n")
PICK_FORMAT = """For each, hand back one line, with ` @@ ` between the parts:
PICK @@ <file path as shown> @@ <line number> @@ <at least six words copied exactly from that line> @@ <the rule, like R2> @@ <what is wrong, one sentence>
A script checks the copied words against that line and throws the pick away if they are not there. Copy, do not retype from memory.
Only real faults. If you are unsure, leave it out.
Last line: DONE <number of picks>."""
T_READ = {
    1: "You are a reader of these files. Your lens: the RULES.\n"
       "Read every file under FILES. Find each line that breaks one of the RULES.\n" + PICK_FORMAT,
    2: "You are a reader of these files. Your lens: the files must agree.\n"
       "Read every file under FILES. Find each place where a file says something another file in this packet does not bear out:\n"
       "a flag, a default, an exit code, a file name, a path, a count, or a step that cannot work as written.\n"
       "Name the file and line it disagrees with in the last part. Count it as a fault only where the RULES allow.\n" + PICK_FORMAT,
}
T_WRITE = """You turn readers' picks into exact edits. PICKS lists lines readers flagged; a script has confirmed each quote is on that line. FILES holds the files in full, each line shown as `number| text`.
1. Judge each pick against the RULES. One line each: VERDICT @@ <pick id> @@ REAL or NOT @@ <why, one sentence>
2. Read the files yourself and catch faults against the RULES that the readers missed.
3. For each real fault in a file of a kind you may edit ({editable}), write one edit block, exactly like this:
=== EDIT
path: <file path as shown>
line: <first line number>
rule: <like R2>
why: <one sentence>
--- before
<one or more whole lines copied exactly from the file, without the `number| ` prefix>
--- after
<the replacement lines>
=== END
`before` must be found exactly once in that file: take in a neighbouring line if it is not. Two edits must not overlap.
4. For a fault an edit cannot fix (a file you may not edit, a file to rename, a choice the owner must make), one line: NOTE @@ <file path> @@ <line number> @@ <what and why>
Last line: DONE <number of edits> edits, <number of notes> notes."""
T_REVIEW1 = """You are a reviewer of proposed edits. Your lens: the RULES.
EDITS lists each edit with its id, the lines around it, and the reason given.
For each edit ask: does it do what a rule says, and only that?
REJECT when it removes a working step, shortens or restyles, adds a rule of its own, changes the meaning beyond the rule, or the fault is not real.
AMEND when the fault is real and the replacement should read differently.
One line for every edit: REVIEW @@ <edit id> @@ ACCEPT or AMEND or REJECT @@ <reason, one sentence>
For each AMEND also give the full replacement:
=== AMEND <edit id>
--- after
<the replacement lines>
=== END
Then, where they exist:
CONFLICT @@ <edit id> @@ <edit id> @@ <how the two contradict or overlap>
MISSED @@ <file path> @@ <line number> @@ <a fault against the RULES, visible in the lines shown, that no edit covers>   (eight at most)
Last line: DONE."""
T_REVIEW = {
    1: T_REVIEW1,
    2: T_REVIEW1.replace("Your lens: the RULES.", "Your lens: the next reader, who follows the edited file with nothing else to go on.").replace(
        "For each edit ask: does it do what a rule says, and only that?",
        "For each edit ask: after this change, can a reader still carry the step out, and does it agree with the lines around it?").replace(
        "REJECT when it removes a working step, shortens or restyles, adds a rule of its own, changes the meaning beyond the rule, or the fault is not real.",
        "REJECT when the edited step is unclear, cannot be carried out, points at something that does not exist, contradicts its neighbours, or loses a working step."),
}
T_DECIDE = """You are the top decider for one workflow. Below you are given the RULES, the EDITS (each with an id and the lines around it), the reviewers' verdicts on every edit (REVIEW 1: the rules lens; REVIEW 2, when there is one: the next-reader lens), and NOTES (faults no edit covers, and edits a script threw out, with the reason).
Decide every edit: keep it, change it, or drop it. Where a reviewer said AMEND or REJECT, or reviewers disagree, you decide. You may add an edit of your own for a fault in NOTES, in files of a kind you may edit ({editable}), when the lines you need are shown to you word for word.
Hand back two parts, in this order.

PART 1. Every edit to apply, each as a block:
=== EDIT
id: <the edit's id, or NEW-1, NEW-2 for your own>
path: <file path>
line: <first line number>
rule: <like R2>
why: <one sentence>
--- before
<whole lines copied exactly from the file as shown to you>
--- after
<the replacement lines>
=== END
`before` must be found exactly once in its file. Two edits must not overlap. Leave a dropped edit out.

PART 2. A line that says only `=== FINAL`, then a report of at most 70 lines in plain words:
- First line: the counts: kept, changed, dropped, added.
- Contested: each edit where you overruled a reviewer: the id, your call, one line of why.
- For the owner: anything an edit cannot do, and anything that needs the owner's yes.
- Beyond these edits: the three changes that would most improve these files, two lines each, from what you have read."""

# Both markers start their line, as in own_lines: the text of an edit may name `=== END` inside a line.
EDIT = re.compile(r"(?ms)^[^\S\n]*=== EDIT[^\n]*\n(.*?)\n--- before\n(.*?)\n--- after\n(.*?)\n?^[^\S\n]*=== END[^\n]*$")
PREFIX = re.compile(r"(?m)^[^\S\n]*\d+\| ?")


class Stop(Exception):
    def __init__(self, code, why):
        super().__init__(why)
        self.code, self.why = code, why


def put(p, t):
    p.parent.mkdir(parents=True, exist_ok=True)
    data = t.encode("utf-8")  # encoded first, then moved into place: the earlier file stays whole until then
    try:
        swap(p, data)
    except PermissionError:
        # Windows moves nothing over a file that a reader holds open, yet lets it be rewritten in place, as before.
        p.write_bytes(data)


def swap(p, data):
    """Write beside `p`, then move over it, so a kill never leaves half a file."""
    p = p.resolve()  # the file itself, so a link stays a link
    # A name of its own for every call: two threads of one process may write the same file. It starts with a dot,
    # so a folder walk leaves out one that a hard kill left behind. Made 0666, a new file gets the umask's mode.
    temp = p.with_name(f".{p.name}.{os.urandom(8).hex()}.tmp")
    os.close(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
    try:
        temp.write_bytes(data)
        if p.exists():
            shutil.copymode(p, temp)
        for wait in (0.1, 0.3, None):
            try:
                temp.replace(p)
                break
            except PermissionError:
                # Windows refuses while an editor, a scanner or a sync client holds the file: that is often brief.
                if wait is None or not os.access(p, os.W_OK):  # a read-only file will not change by waiting
                    raise
                time.sleep(wait)
    finally:
        # copymode may have made the temp read-only, and Windows will not delete a read-only file.
        # A failed cleanup must not hide the error that brought us here.
        with contextlib.suppress(OSError):
            temp.chmod(0o600)
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)


def dump(p, o):
    put(p, json.dumps(o, indent=1, ensure_ascii=False))


def dollars(value):
    """Keep sub-cent ceilings visible without hiding whole cents."""
    return f"{value:.2f}" if Decimal(f"{value:.2f}") == value else str(value)


def norm(s):
    return re.sub(r"\s+", " ", s).strip().strip("`\"'").lower()


def spots(cand, body):
    """Where `cand` sits in `body` as whole lines: text found inside a line is not a line the model was shown.

    Spaces at either end of those lines may be missing from `cand`: models drop indentation and Markdown's line-break spaces.
    """
    return [m.end() for m in re.finditer(r"(?m)^[^\S\n]*(?=" + re.escape(cand) + r"[^\S\n]*$)", body)]


def fit(before, body):
    """The form of `before` that is in the file exactly once as whole lines, and whether line prefixes had to come off."""
    nofence = "\n".join(l for l in before.split("\n") if not l.strip().startswith("```"))
    for cand, pre in ((before, 0), (before.strip("\n"), 0), (nofence, 0), (PREFIX.sub("", before), 1),
                      (PREFIX.sub("", before).strip("\n"), 1)):
        if cand.strip() and len(spots(cand, body)) == 1:
            return cand, pre
    return None, 0


def literal(node):
    """Whether a value runs no code when it is built: a constant, or a tuple, list, set or dict of such values."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(literal(e) for e in node.elts)
    if isinstance(node, ast.Dict):
        return all(k is not None and literal(k) for k in node.keys) and all(literal(v) for v in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return isinstance(node.operand, ast.Constant)
    return False


def only_defines(node):
    """Whether a statement at a bridge's top level, or in a class body there, only defines things when it runs."""
    if isinstance(node, ast.Expr):
        return isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    if isinstance(node, (ast.Import, ast.ImportFrom, ast.Pass)):
        return True
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        parts = [] if isinstance(node, ast.Assign) else [node.annotation]
        if node.value is None or not literal(node.value) or not all(isinstance(t, ast.Name) for t in targets):
            return False
    elif isinstance(node, ast.FunctionDef):
        plain = ("staticmethod", "classmethod", "property")
        if not all(isinstance(d, ast.Name) and d.id in plain for d in node.decorator_list):
            return False
        parts = [node.args] + ([node.returns] if node.returns else [])   # args holds the defaults and annotations
    elif isinstance(node, ast.ClassDef):
        if node.decorator_list or node.keywords or not all(only_defines(n) for n in node.body):
            return False
        parts = node.bases
    else:
        return False
    return not any(isinstance(n, ast.Call) for part in parts for n in ast.walk(part))


def load_bridge(path):
    """prefetch's bridge.py as a module, so every pick is confirmed in this process; None when it cannot be.

    It is imported only when its own top level does no work at import: a docstring, imports, plain names,
    functions and classes that only define things (see only_defines), and the `if __name__ == "__main__":`
    guard with no else. The modules it imports are not checked. It must define `call`.
    No .pyc is written beside it."""
    try:
        src = Path(path).read_text(encoding="utf-8")
        tree = ast.parse(src)
    except (OSError, ValueError, SyntaxError):
        return None
    guard = "__name__ == '__main__'"
    for node in tree.body:
        if only_defines(node):
            continue
        if isinstance(node, ast.If) and not node.orelse and ast.unparse(node.test).replace('"', "'") == guard:
            continue
        return None
    if not any(isinstance(n, ast.FunctionDef) and n.name == "call" for n in tree.body):
        return None
    spec = importlib.util.spec_from_file_location("run_chain_bridge", path)
    mod = importlib.util.module_from_spec(spec)
    was = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        # The text that was checked is what runs: the file may have been rewritten since it was read.
        exec(compile(src, str(path), "exec"), mod.__dict__)
        # A `call` that does not take (index, path, payload) is another contract: the command line still works.
        inspect.signature(mod.call).bind("", "", {})
    except (Exception, SystemExit):  # noqa: BLE001  any failure to load means: use one process a pick, as before
        return None
    finally:
        sys.dont_write_bytecode = was
    return mod if callable(getattr(mod, "call", None)) else None


@contextlib.contextmanager
def only_run(out):
    """Hold the output folder for one run. The system drops the lock if the process dies, so a crash never blocks a resume."""
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "run.lock", "a", encoding="utf-8") as f:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (BlockingIOError, PermissionError):
            raise Stop(2, f"another run is using the output folder {out}. Nothing started.")
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def own_lines(a):
    """A writer's own lines, stripped: the file text quoted in each edit block, from `--- before` on, is left out."""
    own, end = [], r"(?m)^[^\S\n]*=== END.*"
    parts, i = re.split(r"(?m)^(?=[^\S\n]*=== EDIT)", a), 0
    while i < len(parts):
        part, i = parts[i], i + 1
        head, mark, quoted = part.partition("\n--- before\n")
        if not mark or not part.lstrip().startswith("=== EDIT"):
            own += part.split("\n")
            continue
        # Quoted file text may hold EDIT and END lines too. A whole quoted block is passed over as a pair. When the
        # lines never pair up, a quoted EDIT line stood alone: then the first piece with an END line closes the block.
        for paired in (True, False):
            text, j = quoted, i
            while j < len(parts) and len(re.findall(end, text)) <= (j - i if paired else 0):
                text, j = text + parts[j], j + 1
            if len(re.findall(end, text)) > j - i:
                break
        # The last END line closes the block, since quoted text may hold one too. With no END, all the rest is quoted.
        ends = re.split(end, text)
        tail = ends[-1] if len(ends) > 1 else text.partition("=== END")[2]
        own += head.split("\n") + tail.split("\n")
        i = j
    return [l.strip() for l in own]


def resolve(path, pool):
    path = re.sub(r"^(\.?/)+", "", path.strip().strip("`").replace("\\", "/"))
    if path in pool:
        return path
    # A bare name or a shortened path will do; a directory that is not in the pool is another file.
    hit = [f for f in pool if f.endswith("/" + path)]
    return hit[0] if len(hit) == 1 else None


class Chain:
    flight = None  # the stage whose agents are running now, until their receipts are counted

    def __init__(self, cfg_path, args):
        self.args = args
        try:
            cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise Stop(2, f"cannot read the config {cfg_path}: {exc}")
        base = Path(cfg_path).resolve().parent
        try:
            self.src = (base / cfg["source_root"]).resolve()
            rules = base / cfg["rules_file"]
            try:
                self.rules = rules.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise Stop(2, f"cannot read the rules file: {exc}")
            self.out = (base / cfg.get("output", "chain-out")).resolve()
            self.target = (base / cfg["target"]).resolve() if cfg.get("target") else None
            kinds = cfg.get("editable", [".md"])
            # A bare ".md" would become ('.', 'm', 'd') and let nearly any file be edited.
            if not isinstance(kinds, list) or not all(isinstance(k, str) and k.startswith(".") for k in kinds):
                raise Stop(2, 'editable must be a list of file endings that each start with a dot, like [".md"]')
            self.editable = tuple(kinds)
            self.tiers = {}
            for name in TIER_OF.values():
                t = dict(cfg["tiers"][name])
                t.setdefault("effort", cfg.get("effort", "low"))
                t["lenses"] = int(t.get("lenses", 1)) if name in ("readers", "reviewers") else 1
                if t["lenses"] not in (1, 2):
                    raise Stop(2, f"tiers.{name}.lenses must be 1 or 2")
                if (type(t["budget_usd"]) not in (float, int) or not 0 < float(t["budget_usd"]) < math.inf
                        or type(t["jobs"]) is not int or t["jobs"] < 1 or not t.get("model")):
                    raise Stop(2, f"tiers.{name} needs a model, whole-number jobs of 1 or more and budget_usd above zero")
                self.tiers[name] = t
            self.wf = {}
            for w in cfg["workflows"]:
                name = str(w["name"])
                if not re.fullmatch(r"[A-Za-z0-9_]+", name) or name.lower() in {w.lower() for w in self.wf}:
                    raise Stop(2, f"workflow name {name!r}: letters, digits and _ only, and each name once")
                groups = w["slices"] if "slices" in w else [w["files"]]
                self.wf[name] = {f"{name}{i}": self.files_of(g) for i, g in enumerate(groups, 1)}
                if not self.wf[name] or not all(self.wf[name].values()):
                    raise Stop(2, "each workflow needs at least one non-empty slice")
        except (KeyError, TypeError, ValueError, OverflowError, NotImplementedError) as exc:  # glob: absolute pattern
            raise Stop(2, f"the config is missing or has a bad value: {exc}")
        except OSError as exc:
            # The rules file has its own message above: this is the source root or a file under it.
            raise Stop(2, f"cannot read the source files: {exc}")
        if not self.wf:
            raise Stop(2, "the config names no workflows")
        self.slices = {s: f for w in self.wf.values() for s, f in w.items()}
        if self.src.is_relative_to(self.out) or any(
                (self.src / f).resolve().is_relative_to(self.out) for group in self.slices.values() for f in group):
            raise Stop(2, "use a separate output folder that contains no source inputs")
        if len({s.lower() for s in self.slices}) != sum(map(len, self.wf.values())):
            raise Stop(2, "workflow names produce duplicate slice identifiers")
        self.snap = self.out / "src"
        self.launcher = Path(args.launcher or os.environ.get("RUN_CHAIN_LAUNCHER") or HERE / "run_oneshot.py").resolve()
        builtin = HERE / "run_oneshot.py"
        self.builtin = self.launcher == builtin.resolve() or (
            self.launcher.is_file() and builtin.is_file() and self.launcher.samefile(builtin))
        overhead = args.launcher_overhead_usd
        if overhead is not None and (self.builtin or not 0 <= overhead < math.inf):
            raise Stop(2, "--launcher-overhead-usd requires a custom launcher and a finite non-negative amount")
        self.overhead = Decimal(str(ONESHOT_PROBE_USD if overhead is None else overhead))
        self.stat = []
        self.spend = []
        self.successful_stems = {}
        self.bridge_failures = []

    def files_of(self, entries):
        out = []
        # A folder or a pattern never takes in this chain's own output: inside the root, with the progress record an
        # earlier run left. Any other output folder keeps its files in, so the check in __init__ refuses it.
        own = self.out != self.src and self.out.is_relative_to(self.src) and (self.out / "progress.json").is_file()
        for g in entries:
            if "*" in g:
                # As with a folder, hidden files and __pycache__ stay out, unless the pattern itself names them.
                named = [x for x in Path(g).parts if x.startswith(".") or x == "__pycache__"]
                hits = sorted(p for p in self.src.glob(g)
                              if p.is_file() and not (own and p.is_relative_to(self.out))
                              and all(any(fnmatch.fnmatch(x, n) for n in named)
                                     for x in p.relative_to(self.src).parts
                                     if x.startswith(".") or x == "__pycache__"))
            elif (self.src / g).is_dir():
                hits = sorted(p for p in (self.src / g).rglob("*")
                              if p.is_file() and not (own and p.is_relative_to(self.out))
                              and not any(x.startswith(".") or x == "__pycache__"
                                          for x in p.relative_to(self.src).parts))
            else:
                hits = [self.src / g]
            if not hits:
                raise Stop(2, f"nothing matches {g} under the source root")
            for h in hits:
                if not h.is_file():
                    raise Stop(2, f"missing source file: {h}")
                rel = h.relative_to(self.src).as_posix()
                if ".." in Path(rel).parts or not h.resolve().is_relative_to(self.src):
                    raise Stop(2, "every input must be inside the source folder")
                if rel not in out:
                    try:
                        h.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError) as exc:
                        raise Stop(2, f"cannot read {rel} as UTF-8 text: {exc}")
                    out.append(rel)
        return out

    # -- the plan and the cap
    def counts(self):
        n_slices, n_wf = len(self.slices), len(self.wf)
        return {"readers": self.tiers["readers"]["lenses"] * n_slices, "writers": n_slices,
                "reviewers": self.tiers["reviewers"]["lenses"] * n_wf, "deciders": n_wf}

    def ceiling(self, stages):
        c = self.counts()
        limits = [Decimal(str(self.tiers[TIER_OF[s]]["budget_usd"])) * c[TIER_OF[s]] for s in stages]
        return sum(limits) + self.overhead * len(stages), sum(c[TIER_OF[s]] for s in stages)

    def plan_lines(self, stages):
        c = self.counts()
        rows = [f"launcher: {self.launcher}"]
        for s in stages:
            t = self.tiers[TIER_OF[s]]
            rows.append(f"{s} {TIER_OF[s]}: {t['model']} x{c[TIER_OF[s]]}, effort {t['effort']}, {t['jobs']} at once, "
                        f"up to {t['budget_usd']} dollars each")
        most, n = self.ceiling(stages)
        label = "probes" if self.builtin else "custom launcher overheads"
        rows.append(f"Includes {len(stages)} {label} at {self.overhead} dollars each.")
        rows.append(f"{n} agents, at most {dollars(most)} dollars in all. The cap is {self.args.cap_usd:g} dollars")
        return rows

    # -- files
    def text(self, rel):
        return (self.snap / rel).read_text(encoding="utf-8").replace("\r\n", "\n")

    def numbered(self, rel):
        return "\n".join(f"{i}| {l}" for i, l in enumerate(self.text(rel).split("\n"), 1))

    def files_block(self, s):
        return "\n\n".join(f"## FILE: {f}\n{self.numbered(f)}" for f in self.slices[s])

    def snapshot(self, fresh=False):
        for rel in {f for fs in self.slices.values() for f in fs}:
            if not (self.snap / rel).resolve().is_relative_to(self.snap.resolve()):
                raise Stop(2, "snapshot path outside the working copy")
            if fresh or not (self.snap / rel).exists():
                (self.snap / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(self.src / rel, self.snap / rel)

    def load(self, rel):
        return json.loads((self.out / rel).read_text(encoding="utf-8"))

    # Progress outside final/ is the authority for both resume and apply. A directory
    # left over from an interrupted move cannot authorise work on its own.
    def inputs(self, root):
        files = {f for group in self.slices.values() for f in group}
        hashes = {f: hashlib.sha256((root / f).read_bytes()).hexdigest() for f in files}
        data = [str(self.src), self.rules, self.wf, self.editable, hashes]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def fingerprint(self, stage):
        folder = self.out / stage
        if stage == "final":
            files = [folder / "attempt.txt"]
            files += [folder / f"{w}-{suffix}" for w in self.wf for suffix in ("edits.json", "FINAL.md")]
        else:
            files = list((folder / "answers").glob("*.answer.md"))
            # A stage with no packets (nothing to review or decide) starts no launcher and has no receipts.
            if (folder / "answers/results.jsonl").exists() or any((folder / "packets").glob("*.md")):
                files.append(folder / "answers/results.jsonl")
            if stage in ("w1", "w2"):
                files.append(folder / ("picks.json" if stage == "w1" else "edits.json"))
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        if stage != "final":
            hashes["packets"] = sorted(p.name for p in (folder / "packets").glob("*.md"))
            hashes["lenses"] = self.tiers[TIER_OF[stage]]["lenses"]
        return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()

    def checked(self, stages):
        if not (self.out / "progress.json").is_file():
            raise Stop(2, "no verified chain progress. Start from w1.")
        progress = self.load("progress.json")
        if not isinstance(progress, dict) or not isinstance(progress.get("completed"), dict):
            raise Stop(2, "invalid progress record. Start from w1.")
        # A file that is gone or locked is a changed one, not a traceback.
        try:
            same = progress.get("inputs") == self.inputs(self.src) and progress["inputs"] == self.inputs(self.snap)
        except OSError:
            same = False
        if not same:
            raise Stop(2, "source, snapshot or rules changed. Start from w1.")
        for stage in stages:
            recorded = progress["completed"].get(stage)
            try:
                same = bool(recorded) and recorded == self.fingerprint(stage)
            except OSError:
                same = False
            if not same:
                raise Stop(2, f"incomplete or changed {stage}. Finish the chain before applying.")
        return progress

    def save_progress(self):
        temp = self.out / (self.progress["attempt"] + ".tmp")
        dump(temp, self.progress)
        temp.replace(self.out / "progress.json")

    def begin(self, start):
        index = STAGES.index(start)
        previous = self.checked(STAGES[:index]) if index else None
        attempt = str(time.time_ns())
        archive = self.out / "previous" / attempt
        self.progress = {"attempt": attempt, "inputs": previous["inputs"] if previous else None,
                         "completed": {s: previous["completed"][s] for s in STAGES[:index]}}
        old = self.out / "progress.json"
        if old.exists():
            archive.mkdir(parents=True)
            shutil.copyfile(old, archive / old.name)
        # Invalidate the decision before moving any folder, even when resuming w4.
        self.save_progress()
        names = ["final", "STOPPED.md", *STAGES[index:]]
        if start == "w1":
            names.append("src")
        for name in names:
            path = self.out / name
            if path.exists():
                archive.mkdir(parents=True, exist_ok=True)
                path.rename(archive / name)
        if start == "w1":
            self.snapshot(fresh=True)
            self.progress["inputs"] = self.inputs(self.snap)
            self.save_progress()

    # -- agents
    @staticmethod
    def receipts(path):
        if not path.exists():
            return []
        records = []
        # LF only: splitlines would also cut a receipt at a raw U+2028, U+2029 or U+0085 inside a string.
        for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                row = None
            records.append(row if isinstance(row, dict) else {})
        return records

    def accepted(self, stage, rows):
        """Only one successful receipt for a current packet can supply its answer."""
        folder = self.out / stage
        expected = {p.stem: p for p in (folder / "packets").glob("*.md")}
        seen, ok = set(), set()
        for row in rows:
            if not isinstance(row.get("packet"), str):
                continue
            packet = Path(row["packet"])
            name = packet.stem
            if name not in expected or packet not in (expected[name], Path(expected[name].name)):
                continue
            answer = folder / "answers" / f"{name}.answer.md"
            if (name not in seen and row.get("ok") is True and answer.is_file()
                    and answer.stat().st_size and ("answer" not in row or row["answer"] in (str(answer), answer.name))):
                ok.add(name)
            else:
                ok.discard(name)
            seen.add(name)
        self.successful_stems[stage] = ok
        return len(ok), len(expected) - len(seen)

    def oneshot(self, stage, n):
        t = self.tiers[TIER_OF[stage]]
        d = self.out / stage
        put(d / "steps.md", STEPS)
        start = time.time()
        cmd = [sys.executable, str(self.launcher), "--prompt-file", str(d / "steps.md"), "--packets-dir", str(d / "packets"),
               "--model", str(t["model"]), "--effort", str(t["effort"]), "--jobs", str(t["jobs"]),
               "--budget-usd", str(t["budget_usd"]), "--out-dir", str(d / "answers")]
        if n > 10:
            cmd += ["--confirm-count", str(n)]
        # The packets actually written: fewer than planned when some workflows had nothing to review or decide.
        ceiling = Decimal(str(t["budget_usd"])) * n + self.overhead
        if self.builtin:
            cmd += ["--cap-usd", str(ceiling)]
        self.progress["in_flight"] = dict(stage=stage, agents=n, ceiling_usd=str(ceiling),
                                          unknown=n + int(bool(self.overhead)))
        self.flight = self.progress["in_flight"]
        self.save_progress()
        with open(d / "launch.log", "w", encoding="utf-8") as f:
            rc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONUTF8": "1"},
                                stdin=subprocess.DEVNULL, check=False).returncode
        res = d / "answers" / "results.jsonl"
        rows = self.receipts(res)
        ok, missing = self.accepted(stage, rows)
        checks = self.receipts(res.with_name("probes.jsonl"))
        costs = [r.get("cost_usd") if r.get("cost_known") is not False else None for r in rows + checks]
        known = [v for v in costs if type(v) in (int, float) and 0 <= v < math.inf]
        cost = sum(known)
        unknown = len(costs) - len(known) + missing + int(bool(self.overhead) and not checks)
        # Agent receipts only; cost and unknown above also cover the probes.
        agent_known = [v for v in costs[:len(rows)] if type(v) in (int, float) and 0 <= v < math.inf]
        agent_unknown = len(rows) - len(agent_known) + missing
        agents = f"{ok}/{n} answered, {sum(agent_known):.2f} dollars"
        if agent_unknown:
            agents += f" plus {agent_unknown} unknown"
        receipt = dict(attempt=self.progress["attempt"], stage=stage, agents=n, answered=ok, missing=missing,
                       probes=len(checks), overhead_usd=str(self.overhead), reported_usd=cost, unknown=unknown, exit=rc)
        with (self.out / "spend.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(receipt) + "\n")
        self.spend.append(receipt)
        self.flight = None
        self.progress.pop("in_flight")
        self.save_progress()
        line = (f"{stage}: {t['model']} x{n}, exit {rc}, {agents}, {missing} missing receipts, "
                f"{len(checks)} probes reported, total {cost:.6f} dollars reported, {unknown} unknown, "
                f"{time.time() - start:.0f} s")
        print(line, flush=True)
        self.stat.append(line)
        failed = rc not in OK_EXITS or not ok
        if failed:
            try:
                print((d / "launch.log").read_text(encoding="utf-8", errors="replace")[-1500:])
            except OSError:  # a log that is gone or locked must not replace the stop below
                pass
        if stage == "w4" and (ok != n or len(rows) != n or rc == 10):
            absent = sorted({p.stem for p in (d / "packets").glob("*.md")} - self.successful_stems[stage])
            raise Stop(4, f"incomplete deciders: {', '.join(absent) or 'inconsistent receipts'}")
        if failed:
            detail = "no successful answers" if not ok else "launcher failed"
            raise Stop(4, f"stopped at {stage}: {detail}, launcher exited {rc}")

    def answer(self, stage, stem):
        known = self.successful_stems
        if stage not in known:
            rows = self.out / stage / "answers" / "results.jsonl"
            if not rows.exists():
                return ""
            self.accepted(stage, self.receipts(rows))
        if stem not in known[stage]:
            return ""
        p = self.out / stage / "answers" / f"{stem}.answer.md"
        return p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n") if p.exists() else ""

    def failed(self, stage, stem):
        """A packet went out for this stem and no accepted answer came back: its silence is not evidence."""
        if not (self.out / stage / "packets" / f"{stem}.md").is_file():
            return False
        self.answer(stage, stem)
        return stem not in self.successful_stems.get(stage, set())

    # -- the pick check
    def locate(self, s, path, line, words):
        rel, w = resolve(path, self.slices[s]), norm(words)
        if not rel or len(w) < 12:
            return None
        m = re.search(r"\d+", line)
        if m and len(m.group()) > 9:  # no line number is that long, and from 3.11 int() refuses past 4300 digits
            return None
        n = int(m.group()) if m else 0
        if self.args.bridge:
            return (rel, n) if n >= 1 and self.bridge_confirms(rel, n, words.strip()) else None
        lines = self.text(rel).split("\n")
        # With no line number there is no window: only words found exactly once will do.
        for i in sorted(range(max(1, n - 3), min(len(lines), n + 3) + 1) if n >= 1 else (), key=lambda i: abs(i - n)):
            if w in norm(lines[i - 1]):
                return rel, i
        hits = [i for i, l in enumerate(lines, 1) if w in norm(l)]
        return (rel, hits[0]) if len(hits) == 1 else None

    def bridge_confirms(self, rel, n, words):
        """Confirm one pick: through the bridge's own `call`, imported once, or else one bridge process a pick."""
        if not hasattr(self, "_bridge"):
            self._bridge = load_bridge(self.args.bridge)
        if self._bridge is not None:
            return self.confirm_in_process(self._bridge, rel, n, words)
        return self.confirm_by_process(rel, n, words)

    def confirm_in_process(self, mod, rel, n, words):
        # The same request `bridge.py INDEX confirm PATH LINE "words"` sends, and the same verdict: CONFIRMED or not.
        # bridge.call prints and exits 3 when the index is not live, 4 when the holder refuses.
        said = io.StringIO()
        began = time.monotonic()
        try:
            with contextlib.redirect_stdout(said):
                out = mod.call(str(self.args.live_index), "/confirm", {"path": rel, "line": int(n), "quote": words})
        except SystemExit as exc:
            # Exit 3 with "busy": true is a live holder that was too slow: by process that pick is dropped as timed out.
            if exc.code == 3 and re.search(r'"busy"\s*:\s*true', said.getvalue()):
                return self.bridge_fails(rel, n, words, "the bridge timed out", said.getvalue())
            if exc.code == 3:
                raise Stop(5, f"the live index {self.args.live_index} is not live: {said.getvalue().strip()[:300]}")
            why = "the holder refused (exit 4)" if exc.code == 4 else f"the bridge failed (exit {exc.code})"
            return self.bridge_fails(rel, n, words, why, said.getvalue())
        except Exception as exc:  # noqa: BLE001  a bridge process would exit 1 here: the pick is dropped and counted
            return self.bridge_fails(rel, n, words, f"the bridge failed ({type(exc).__name__})", str(exc))
        if time.monotonic() - began > 120:  # by process this answer came too late and the pick is dropped: so here
            return self.bridge_fails(rel, n, words, "the bridge timed out (120 s)")
        if not isinstance(out, dict):
            return self.bridge_fails(rel, n, words, f"the bridge gave no verdict ({type(out).__name__})", repr(out))
        return bool(out.get("confirmed"))

    def bridge_fails(self, rel, n, words, reason, detail=""):
        """The bridge gave no verdict on this pick: it is dropped and counted with its reason, and the run goes on."""
        self.bridge_failures.append({"path": rel, "line": n, "words": words, "reason": reason,
                                     "detail": detail.strip()[-300:]})
        return False

    def confirm_by_process(self, rel, n, words):
        cmd = [sys.executable, "-I", "-B", str(self.args.bridge), str(self.args.live_index), "confirm", rel, str(n), words]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=120, stdin=subprocess.DEVNULL, check=False)
        except subprocess.TimeoutExpired:
            return self.bridge_fails(rel, n, words, "the bridge timed out (120 s)")
        except (OSError, ValueError) as exc:  # a NUL in the words, a command line too long
            return self.bridge_fails(rel, n, words, f"the bridge could not start ({type(exc).__name__})", str(exc))
        out = r.stdout.decode("utf-8", "replace")
        if r.returncode == 3:
            raise Stop(5, f"the live index {self.args.live_index} is not live: {out.strip()[:300]}")
        if r.returncode and not out.lstrip().startswith("NOT CONFIRMED"):
            why = "the holder refused (exit 4)" if r.returncode == 4 else f"the bridge failed (exit {r.returncode})"
            return self.bridge_fails(rel, n, words, why, out.strip() or r.stderr.decode("utf-8", "replace"))
        return r.returncode == 0 and out.lstrip().startswith("CONFIRMED")

    # -- the edit check
    def parse_edits(self, a, pool, tag):
        good, dropped = [], []
        blocks = []
        # Each block is matched on its own, so one with no END cannot run on into the next.
        for part in re.split(r"(?m)^(?==== EDIT)", a):
            found = EDIT.findall(part)
            blocks += [(*m, True) for m in found]
            if not found and part.startswith("=== EDIT"):
                head, _, rest = part.partition("\n--- before\n")
                before, _, after = rest.partition("\n--- after\n")
                blocks.append((head, before, after, False))
        for head, before, after, whole in blocks:
            h = dict(re.findall(r"(?m)^(id|path|line|rule|why)[ \t]*:[ \t]*(.*)$", head))
            e = {"id": h.get("id", "").strip() or f"{tag}-{len(good) + len(dropped) + 1:02d}", "path": h.get("path", ""),
                 "line": h.get("line", ""), "rule": h.get("rule", ""), "why": h.get("why", ""), "before": before, "after": after}
            if not whole:
                dropped.append({**e, "dropped": "the block is incomplete: a part or its own `=== END` is missing"})
                continue
            rel = resolve(e["path"], pool)
            if not rel:
                dropped.append({**e, "dropped": "the path is not one of the files"})
                continue
            e["path"] = rel
            if not rel.endswith(self.editable):
                dropped.append({**e, "dropped": "a file of a kind not to be edited: a NOTE was wanted"})
                continue
            body = self.text(rel)
            cand, pre = fit(before, body)
            if cand is None:
                dropped.append({**e, "dropped": f"`before` is in the file {len(spots(before.strip(chr(10)), body))} times, not once"})
                continue
            e["before"] = cand
            if not pre and cand != before and cand == before.strip("\n"):
                e["after"] = after.strip("\n")  # the blank lines around both parts go together, or one is added to the file
            if pre:
                e["after"] = PREFIX.sub("", after)
            elif cand not in (before, before.strip("\n")):
                # Fence lines came off `before` to make it fit: the same wrapper must come off `after`, never an inner block.
                old, ls = before.strip("\n").split("\n"), after.strip("\n").split("\n")
                fences = [i for i, l in enumerate(ls) if l.strip().startswith("```")]
                bare_fence = [ls[i].strip() == "```" for i in fences]
                ends = [0, len(ls) - 1]
                # A fence that names a language only opens. So "```, ```bash, ```, ```" is a block inside a wrapper,
                # while four bare fences may just as well be two blocks side by side.
                nested = (fences[:1] + fences[-1:] == ends and len(fences) % 2 == 0 and bare_fence[-1]
                          and not all(bare_fence[1:-1:2]) and all(bare_fence[2:-1:2]))
                top, bottom = (l.strip().startswith("```") for l in (old[0], old[-1]))
                if fences == ends or nested:
                    e["after"] = "\n".join(ls[1:-1])
                elif len(ls) > 1 and top != bottom and fences == [ends[bottom]]:   # half a wrapper, at the same end of both
                    e["after"] = "\n".join(ls[1:] if top else ls[:-1])
                elif len(fences) % 2 or fences[:1] + fences[-1:] == ends:
                    dropped.append({**e, "dropped": "`before` fits only without its code fences, and the fences in `after` are unclear"})
                    continue
            if e["before"] == e["after"]:
                dropped.append({**e, "dropped": "before and after are the same"})
                continue
            good.append(e)
        return good, dropped

    def shown(self, e, n=8):
        body = self.text(e["path"])
        i = (spots(e["before"], body) or [body.index(e["before"])])[0]  # its own line, not the same text inside another
        a = body[:i].count("\n")
        b = a + e["before"].count("\n")
        ls = body.split("\n")
        return (f"### {e['id']}   {e['path']}   line {a + 1}   {e['rule']}\nwhy: {e['why']}\n--- the {n} lines above\n"
                + "\n".join(ls[max(0, a - n):a]) + f"\n--- before\n{e['before']}\n--- after\n{e['after']}\n--- the {n} lines below\n"
                + "\n".join(ls[b + 1:b + 1 + n]) + "\n")

    # -- the stages
    def w1(self):
        lenses = range(1, self.tiers["readers"]["lenses"] + 1)
        for s in self.slices:
            for lens in lenses:
                put(self.out / "w1/packets" / f"{s}-{lens}.md",
                    f"# TASK\n{T_READ[lens]}\n\n# RULES\n{self.rules}\n\n# FILES\n{self.files_block(s)}\n")
        self.oneshot("w1", len(lenses) * len(self.slices))
        picks, raw, bad = {}, 0, 0
        for s in self.slices:
            picks[s] = []
            for lens in lenses:
                for line in self.answer("w1", f"{s}-{lens}").split("\n"):
                    if not line.strip().startswith("PICK"):
                        continue
                    raw += 1
                    p = [x.strip() for x in line.split("@@")]
                    hit = self.locate(s, p[1], p[2], p[3]) if len(p) >= 6 else None
                    if not hit:
                        bad += 1
                        continue
                    picks[s].append({"id": f"{s}-{lens}-{len(picks[s]) + 1}", "path": hit[0], "line": hit[1],
                                     "words": p[3], "rule": p[4], "why": p[5]})
        dump(self.out / "w1/picks.json", picks)
        how = "by the script"
        if self.args.bridge:
            how = "by bridge.py on the live index, " + (
                "in this process" if getattr(self, "_bridge", None) is not None else "one process a pick")
        self.stat.append(f"    picks: {raw} handed back, {raw - bad} confirmed on their line, {bad} thrown out ({how})")
        if self.bridge_failures:
            dump(self.out / "w1/bridge_failures.json", self.bridge_failures)
            reasons = [f["reason"] for f in self.bridge_failures]
            tally = ", ".join(f"{reasons.count(r)} {r}" for r in dict.fromkeys(reasons))
            self.stat.append(f"    of those thrown out, {len(reasons)} dropped because the bridge failed on the pick: {tally} "
                             f"(listed in w1/bridge_failures.json)")

    def w2(self):
        picks = self.load("w1/picks.json")
        task = T_WRITE.replace("{editable}", ", ".join(self.editable))
        readers = range(1, self.tiers["readers"]["lenses"] + 1)
        for s in self.slices:
            gaps = [f"(reader lens {lens} failed on this slice and flagged nothing because it did not answer: "
                    f"read the files yourself for that lens)" for lens in readers if self.failed("w1", f"{s}-{lens}")]
            pl = "\n".join([" @@ ".join(str(p[k]) for k in ("id", "path", "line", "words", "rule", "why"))
                            for p in picks.get(s, [])] + gaps) or "(the readers flagged nothing here)"
            put(self.out / "w2/packets" / f"{s}.md",
                f"# TASK\n{task}\n\n# RULES\n{self.rules}\n\n# PICKS\n{pl}\n\n# FILES\n{self.files_block(s)}\n")
        self.oneshot("w2", len(self.slices))
        out = {}
        for s in self.slices:
            a = self.answer("w2", s)
            good, dropped = self.parse_edits(a, self.slices[s], f"E-{s}")
            for i, e in enumerate(good, 1):
                e["id"] = f"E-{s}-{i:02d}"
            lines = own_lines(a)
            if self.failed("w2", s):
                lines.insert(0, f"NOTE @@ {', '.join(self.slices[s])} @@ - @@ the writer for slice {s} failed: these "
                                f"files were not judged, so no edits here does not mean they are clean")
            out[s] = {"edits": good, "dropped": dropped, "notes": [l for l in lines if l.startswith("NOTE")],
                      "real": sum(1 for l in lines if re.match(r"VERDICT[^@]*@@[^@]*@@\s*REAL", l)),
                      "not": sum(1 for l in lines if re.match(r"VERDICT[^@]*@@[^@]*@@\s*NOT", l))}
        dump(self.out / "w2/edits.json", out)
        t = lambda k: sum(len(v[k]) if isinstance(v[k], list) else v[k] for v in out.values())
        self.stat.append(f"    picks judged real {t('real')}, not {t('not')}; edits that fit their file {t('edits')}, "
                         f"thrown out {t('dropped')}; notes {t('notes')}")

    def review(self, w, lens):
        stem = f"{w}-{lens}"
        if not (self.out / "w3/packets" / f"{stem}.md").is_file():
            return "(no reviewer was started for this workflow: the writers produced no edits to review)"
        if self.failed("w3", stem):
            return "(this reviewer failed: no verdicts; treat every edit as unreviewed by this lens)"
        return self.answer("w3", stem)

    def edit_blocks(self, ed, w):
        return "\n".join(self.shown(e) for s in self.wf[w] for e in ed[s]["edits"]) or "(no edits)"

    def with_edits(self, ed, w, dropped=False):
        return any(ed[s]["edits"] or (dropped and ed[s]["dropped"]) for s in self.wf[w])

    def w3(self):
        ed = self.load("w2/edits.json")
        lenses = range(1, self.tiers["reviewers"]["lenses"] + 1)
        todo = [w for w in self.wf if self.with_edits(ed, w)]
        for w in todo:
            for lens in lenses:
                put(self.out / "w3/packets" / f"{w}-{lens}.md",
                    f"# TASK\n{T_REVIEW[lens]}\n\n# RULES\n{self.rules}\n\n# EDITS\n{self.edit_blocks(ed, w)}\n")
        idle = [w for w in self.wf if w not in todo]
        if idle:
            self.stat.append(f"w3: no reviewer started for workflow {', '.join(idle)}: the writers produced no edits to review")
        if todo:
            self.oneshot("w3", len(lenses) * len(todo))
        c = {"ACCEPT": 0, "AMEND": 0, "REJECT": 0}
        for w in todo:
            for lens in lenses:
                for m in re.findall(r"(?m)^REVIEW\s*@@[^@]*@@\s*(ACCEPT|AMEND|REJECT)", self.answer("w3", f"{w}-{lens}")):
                    c[m] += 1
        self.stat.append(f"    reviews: accept {c['ACCEPT']}, amend {c['AMEND']}, reject {c['REJECT']} "
                         f"({len(lenses)} reviewer(s) an edit)")

    def w4(self):
        ed = self.load("w2/edits.json")
        task = T_DECIDE.replace("{editable}", ", ".join(self.editable))
        lenses = range(1, self.tiers["reviewers"]["lenses"] + 1)
        todo = [w for w in self.wf if self.with_edits(ed, w, dropped=True)]
        for w in todo:
            notes = "\n".join(n for s in self.wf[w] for n in ed[s]["notes"]) or "(none)"
            thrown = "\n".join(f"{d['id']} ({d['path']}, line {d['line']}, {d['rule']}): {d['why']} -- thrown out: {d['dropped']}\n"
                               f"--- before\n{d['before']}\n--- after\n{d['after']}\n"
                               for s in self.wf[w] for d in ed[s]["dropped"]) or "(none)"
            reviews = "".join(f"# REVIEW {lens}\n{self.review(w, lens)}\n\n" for lens in lenses)
            put(self.out / "w4/packets" / f"{w}.md",
                f"# TASK\n{task}\n\n# RULES\n{self.rules}\n\n# EDITS\n{self.edit_blocks(ed, w)}\n\n{reviews}"
                f"# NOTES\n{notes}\n\n## Edits a script threw out\n{thrown}\n")
        if todo:
            self.oneshot("w4", len(todo))
        staged = self.out / "w4/decisions"
        for w in self.wf:
            if w not in todo:
                # Nothing to decide: no decider is paid, and the report carries the notes forward.
                notes = [n for s in self.wf[w] for n in ed[s]["notes"]]
                dump(staged / f"{w}-edits.json", {"edits": [], "dropped": []})
                put(staged / f"{w}-FINAL.md", "kept 0, changed 0, dropped 0, added 0\n"
                    "No decider was started: the writers produced no edits for this workflow, so there was nothing "
                    "to review or decide.\n\nFor the owner (notes from the writers):\n"
                    + ("\n".join(f"- {n}" for n in notes) or "(none)") + "\n")
                self.stat.append(f"    workflow {w}: no decider started, no edits to decide; {len(notes)} notes in the report")
                continue
            a = self.answer("w4", w)
            # The last marker opens the report: an edit may quote the marker line itself.
            cut = list(re.finditer(r"(?m)^=== FINAL[ \t]*$", a))
            if not cut or not a[cut[-1].end():].strip():
                raise Stop(4, f"missing or incomplete final report for workflow {w}")
            head, final = a[:cut[-1].start()], a[cut[-1].end():]
            pool = sorted({f for s in self.wf[w] for f in self.slices[s]})
            good, dropped = self.parse_edits(head, pool, f"F-{w}")
            dump(staged / f"{w}-edits.json", {"edits": good, "dropped": dropped})
            put(staged / f"{w}-FINAL.md", final.strip() + "\n")
            self.stat.append(f"    workflow {w}: {len(good)} decided edits fit their file, {len(dropped)} do not; "
                             f"report {len(final.strip().splitlines())} lines")
        put(staged / "attempt.txt", self.progress["attempt"])
        if self.checked(STAGES[:-1])["attempt"] != self.progress["attempt"]:
            raise Stop(4, "another attempt replaced this run")
        try:
            staged.rename(self.out / "final")
        except OSError as exc:
            # A file held open on Windows refuses the move: stop with a report, the decisions stay in w4/decisions.
            raise Stop(4, f"cannot move {staged} to {self.out / 'final'}: {exc}")

    def summary(self, why, stopped=False):
        report = "STOPPED.md" if stopped else "final/SUMMARY.md"
        totals = {k: sum(r[k] for r in self.spend)
                  for k in ("agents", "answered", "probes", "reported_usd", "unknown")}
        self.stat.append("This invocation: {answered}/{agents} answered, {probes} probes reported, "
                         "{reported_usd:.6f} dollars reported, {unknown} unknown.".format(**totals))
        put(self.out / report, f"# The chain: {why}\n\n" + "\n".join(self.stat) + "\n")
        print(f"\n{why}\n" + "\n".join(self.stat))

    def run(self, start):
        stages = STAGES[STAGES.index(start):]
        most, n = self.ceiling(stages)
        if most > Decimal(str(self.args.cap_usd)) and not self.args.over_cap_ok:
            print("\n".join(self.plan_lines(stages)))
            raise Stop(3, f"over the cap: {n} agents could spend {dollars(most)} dollars, over the cap of "
                          f"{self.args.cap_usd:g}. Nothing started. Raise --cap-usd or pass --over-cap-ok.")
        with only_run(self.out):
            return self.run_stages(start, stages)

    def run_stages(self, start, stages):
        self.begin(start)
        try:
            for st in stages:
                getattr(self, st)()
                self.progress["completed"][st] = self.fingerprint(st)
                self.save_progress()
        except Stop as stop:
            self.summary(stop.why, stopped=True)
            raise
        except BaseException as exc:
            # Ctrl-C or a full disk is no Stop, but the money spent so far is still reported. The error itself goes on.
            with contextlib.suppress(Exception):
                if self.flight:  # agents were started and their receipts not counted: say so, not 0 dollars
                    self.spend.append(dict(agents=self.flight["agents"], answered=0, probes=0, reported_usd=0,
                                           unknown=self.flight["unknown"]))
                    self.stat.append("{stage}: stopped while {agents} agents ran; cost unknown, at most {ceiling_usd} dollars. "
                                     "See {stage}/answers for the receipts.".format(**self.flight))
                self.summary(f"stopped by {type(exc).__name__}: {exc}".rstrip(": "), stopped=True)
            raise
        failed = sum(r["agents"] - r["answered"] for r in self.spend)
        # Stages reused from an earlier invocation still feed final/, so their failed agents count too.
        failed += sum(self.failed(st, p.stem) for st in STAGES[:STAGES.index(start)]
                      for p in (self.out / st / "packets").glob("*.md"))
        self.summary(f"the chain ran with {failed} failed agent{'s' * (failed != 1)}; their silence is not "
                     f"evidence" if failed else "the chain ran to its end")
        self.progress["completed"]["final"] = self.fingerprint("final")
        self.save_progress()
        return 6 if failed else 0

    def dry(self, start="w1"):
        self.snap = self.src
        for w, sl in self.wf.items():
            for s, files in sl.items():
                print(s, w, len(files), "files", sum(len(self.numbered(f)) for f in files), "chars")
        print("\n".join(self.plan_lines(STAGES[STAGES.index(start):])))
        return 0

    def edit_target(self, target, workflow, rel):
        path = target / rel
        if (not path.resolve().is_relative_to(target) or not rel.endswith(self.editable)
                or not any(rel in files for files in self.wf[workflow].values())):
            raise Stop(2, "edit outside the permitted files")
        return path

    def apply(self, target):
        # One at a time: the whole record of applied edits is loaded once and rewritten at each edit.
        with only_run(self.out):
            return self.apply_edits(target)

    def apply_edits(self, target):
        self.checked([*STAGES, "final"])
        decisions = {w: self.load(f"final/{w}-edits.json")["edits"] for w in self.wf}
        for w, edits in decisions.items():
            for e in edits:
                self.edit_target(target, w, e["path"])
        rep = []
        # What went in, by target, file and file hash: the text alone cannot show whether an edit is already there.
        book, report = self.out / "final/applied.json", self.out / "final/APPLY.md"
        record = self.load("final/applied.json") if book.is_file() else {}
        seen = record.setdefault(str(target), {})
        keyed = {f"{w}:{i}": e for w, edits in decisions.items() for i, e in enumerate(edits)}
        for w, edits in decisions.items():
            for i, e in enumerate(edits):
                f = self.edit_target(target, w, e["path"])
                if not f.is_file():
                    rep.append(f"NOT APPLIED  {e['id']}  {e['path']}: the file is not in the target")
                    continue
                try:
                    data = f.read_bytes()
                    raw = data.decode("utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    rep.append(f"NOT APPLIED  {e['id']}  {e['path']}: cannot read the file as UTF-8 text: {exc}")
                    continue
                body = raw.replace("\r\n", "\n")
                key, state = f"{w}:{i}", hashlib.sha256(data).hexdigest()
                states = seen.setdefault(e["path"], {})
                if state not in states:
                    # New here, or changed by someone else since: keep the recorded edits that were not undone.
                    ever = {k for keys in states.values() for k in keys}
                    states[state] = [k for k, o in keyed.items() if k in ever and o["after"] in body
                                     and (o["before"] in o["after"] or fit(o["before"], body)[0] is None)]
                if key in states[state]:
                    rep.append(f"already in   {e['id']}  {e['path']}: applied by an earlier run, left as it is")
                    continue
                cand, _ = fit(e["before"], body)
                if cand is None:
                    rep.append(f"NOT APPLIED  {e['id']}  {e['path']}: `before` is no longer in the file exactly once")
                    continue
                new = e["after"]
                at = spots(cand, body)[0]
                old = cand + "\n" if new == "" and body.startswith(cand + "\n", at) else cand
                # Splice only what differs into the raw text, so every other line keeps its own ending.
                same = len(os.path.commonprefix([old, new]))
                at, old, new = at + same, old[same:], new[same:]
                same = len(os.path.commonprefix([old[::-1], new[::-1]]))
                old, new = old[:len(old) - same], new[:len(new) - same]
                ends = re.findall(r"\r?\n", raw)
                start, stop = (n + ends[:body.count("\n", 0, n)].count("\r\n") for n in (at, at + len(old)))
                eol = "\r\n" if 2 * ends.count("\r\n") > len(ends) else "\n"
                data = (raw[:start] + new.replace("\n", eol) + raw[stop:]).encode("utf-8")
                # Record first: after a kill between the two writes, the file's old hash shows the edit is not in.
                mark = hashlib.sha256(data).hexdigest()
                was = states.get(mark)
                states[mark] = states[state] + [key]
                try:
                    swap(book, json.dumps(record, indent=1).encode("utf-8"))
                    swap(f.resolve(), data)
                except OSError as exc:
                    # Nothing went in: take the edit back out of the record, and go on to the next one.
                    if was is None:
                        del states[mark]
                    else:
                        states[mark] = was
                    with contextlib.suppress(OSError):
                        swap(book, json.dumps(record, indent=1).encode("utf-8"))
                    rep.append(f"NOT APPLIED  {e['id']}  {e['path']}: cannot write the file: {exc}")
                    continue
                rep.append(f"applied      {e['id']}  {e['path']}")
        written = True
        try:
            earlier = "\n" + report.read_text(encoding="utf-8") if report.is_file() else ""
            swap(report, (f"# Applied to {target}\n\n" + "\n".join(rep) + "\n" + earlier).encode("utf-8"))
        except (OSError, ValueError) as exc:
            # The edits are in and recorded: a report that cannot be written must not hide what was done.
            written = False
            print(f"run_chain: cannot write the report {report}, the list below is the only copy: {exc}", file=sys.stderr)
        n = sum(r.startswith("applied") for r in rep)
        already = sum(r.startswith("already in") for r in rep)
        left = len(rep) - n - already
        print(f"{n} applied, " + (f"{already} already applied, " if already else "") + f"{left} not")
        print("\n".join(r for r in rep if not (written and r.startswith("applied"))))
        if written:
            print(f"report: {self.out / 'final/APPLY.md'}")
        return 1 if left else 0


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    doc, mark, rest = (__doc__ or "").partition("\nThe config is")  # python -OO strips the docstring
    ap = argparse.ArgumentParser(prog="run_chain.py", description=doc, epilog=mark + rest,
                                 formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    ap.add_argument("command", choices=["dry", "run", "apply"])
    ap.add_argument("config", help="the chain's JSON config")
    ap.add_argument("stage", nargs="?", default="w1", choices=STAGES, help="with run: the stage to start from (default w1)")
    ap.add_argument("--cap-usd", type=float, default=5.0, help="the most the planned agents may cost, in dollars (default 5)")
    ap.add_argument("--over-cap-ok", action="store_true", help="start even when the plan is over the cap")
    ap.add_argument("--live-index", help="with --bridge: the live index folder that bridge.py confirms picks in")
    ap.add_argument("--bridge", help="with --live-index: the path to prefetch's bridge.py")
    ap.add_argument("--target", help="with apply: the folder to write the edits into (default: the config's target)")
    ap.add_argument("--launcher-overhead-usd", type=float,
                    help="Custom launcher only: per-stage overhead in USD, e.g. 0 for a free stub")
    ap.add_argument("--launcher", help="the launcher to start agents with (default: run_oneshot.py beside this script; "
                                       "the RUN_CHAIN_LAUNCHER variable works too). For tests.")
    a = ap.parse_args(argv)
    if bool(a.live_index) != bool(a.bridge):
        ap.error("--live-index and --bridge go together")
    if a.bridge and not Path(a.bridge).is_file():
        ap.error(f"no bridge at {a.bridge}")
    if a.live_index and not Path(a.live_index).is_dir():
        ap.error(f"no live index folder at {a.live_index}")
    if not 0 < a.cap_usd < math.inf:
        ap.error("--cap-usd must be above zero")
    try:
        chain = Chain(a.config, a)
        if a.command == "dry":
            return chain.dry(a.stage)
        if a.command == "run":
            if not chain.launcher.is_file():
                raise Stop(2, f"no launcher at {chain.launcher}")
            return chain.run(a.stage)
        target = Path(a.target).resolve() if a.target else chain.target
        if not target or not target.is_dir():
            raise Stop(2, "apply needs a target folder: --target FOLDER, or \"target\" in the config")
        return chain.apply(target)
    except Stop as stop:
        print(f"run_chain: {stop.why}", file=sys.stderr)
        return stop.code
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"run_chain: invalid or incomplete run data: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
