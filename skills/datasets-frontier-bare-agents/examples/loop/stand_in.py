"""A stand-in for run_oneshot.py, for rehearsing a chain without a model: it answers each tier in the chain's own formats, from
the packet alone. Readers pick one real line a file, writers propose one harmless edit a file, reviewers accept and the
decider keeps nothing, so nothing is ever applied. No model, no network. Use: run_chain.py run CONFIG --launcher THIS_FILE
--launcher-overhead-usd 0"""
import json, re, sys
from pathlib import Path
a = sys.argv[1:]
val = lambda f: a[a.index(f) + 1]
packets, out = Path(val("--packets-dir")), Path(val("--out-dir"))
stage = out.parent.name
out.mkdir(parents=True, exist_ok=True)
def files(text):
    found, cur = {}, None
    for line in text.split("# FILES", 1)[-1].split("\n"):
        m = re.match(r"## FILE: (.+)", line)
        if m:
            cur = found.setdefault(m[1].strip(), [])
        elif cur is not None:
            n = re.match(r"\s*(\d+)\| ?(.*)", line)
            if n:
                cur.append((int(n[1]), n[2]))
    return found
for p in sorted(packets.glob("*.md")):
    text = p.read_text(encoding="utf-8")
    if stage == "w1":
        picks = []
        for path, lines in files(text).items():
            for n, s in lines:
                if len(s.split()) >= 8 and "@@" not in s and len(s) < 200:
                    picks.append(f"PICK @@ {path} @@ {n} @@ {s.strip()} @@ R1 @@ stand-in pick")
                    break
        answer = "\n".join(picks + [f"DONE {len(picks)}"])
    elif stage == "w2":
        blocks = []
        for path, lines in files(text).items():
            texts = [s for _, s in lines]
            for n, s in lines:
                if s.strip() and texts.count(s) == 1 and len(s) > 30 and "===" not in s and "---" not in s:
                    blocks.append(f"=== EDIT\npath: {path}\nline: {n}\nrule: R1\nwhy: stand-in edit\n--- before\n{s}\n--- after\n{s} \n=== END")
                    break
        answer = "\n".join(blocks + [f"DONE {len(blocks)} edits, 0 notes."])
    elif stage == "w3":
        ids = re.findall(r"(?m)^### (\S+)", text)
        answer = "\n".join([f"REVIEW @@ {i} @@ ACCEPT @@ stand-in" for i in ids] + ["DONE."])
    else:
        answer = "=== FINAL\nkept 0, changed 0, dropped all, added 0\nstand-in decider: nothing is applied.\n"
    (out / (p.stem + ".answer.md")).write_text(answer, encoding="utf-8")
    with open(out / "results.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"packet": str(p), "ok": True, "cost_usd": 0.0}) + "\n")
