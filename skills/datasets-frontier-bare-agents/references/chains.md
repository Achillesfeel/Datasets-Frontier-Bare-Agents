# Run a four-tier review chain

[`run_chain.py`](../scripts/run_chain.py) passes files through readers, writers, reviewers and deciders, with script checks between tiers. Agents start through [`run_oneshot.py`](../scripts/run_oneshot.py) with one packet and no tools.

- Use a chain to check many files against written rules and get exact edits.
- See [`SKILL.md`](../SKILL.md) for smaller jobs or work that needs tools.

## Know what needs authority

| Step | Cost and authority | Success |
|---|---|---|
| `dry` | Free, writes nothing | Exit 0 and a printed plan |
| `run` | Paid, needs approval for data, models, agent count and ceiling | Exit 0 and a complete `final/SUMMARY.md`. Exit 6 also writes `final/`, with the failed agents named in the summary |
| `apply` | No model cost, needs separate approval to edit the target | Exit 0 and every edit marked `applied` in `final/APPLY.md` |

- `run` sends the listed files and rules to the models.
- The `src` folder inside the output folder is a copied snapshot, not a sandbox.

## Start with one file

Create a job folder outside the skill.

- Put `Choose the color for the status label before you save the page.` in `source/GUIDE.md`.
- Put `R1. Use Australian spelling. Change only the misspelt word.` in `RULES.md`.
- Copy `source` to `worktree`.
- Save this as `chain.json`.

```json
{
  "source_root": "source",
  "rules_file": "RULES.md",
  "workflows": [{"name": "A", "files": ["GUIDE.md"]}],
  "tiers": {
    "readers": {"model": "haiku", "jobs": 1, "budget_usd": 0.10},
    "writers": {"model": "sonnet", "jobs": 1, "budget_usd": 0.30},
    "reviewers": {"model": "opus", "jobs": 1, "budget_usd": 0.60},
    "deciders": {"model": "fable", "jobs": 1, "budget_usd": 1.00}
  },
  "output": "chain-out",
  "target": "worktree"
}
```

Run commands from the Bare Agents skill folder, in a clone or an installed copy. Replace `JOB` with the full path to the job folder. Use `python3` on Linux.

**1. Plan for free**

```sh
python -I -B scripts/run_chain.py dry "JOB/chain.json"
```

- Expect four agents and a US$2.20 ceiling, including four US$0.05 probes.
- Check the launcher path and compare the ceiling with the cap. `dry` exits 0 even above the cap.

**2. Run after spending approval**

```sh
python -I -B scripts/run_chain.py run "JOB/chain.json" --cap-usd 2.20
```

- Check that every tier shows `1/1 answered`. On a file with no faults, w3 and w4 start no agent and say why.
- Read `final/A-FINAL.md` and `final/A-edits.json`. Entries under `dropped` will not be applied.

**3. Apply after separate edit approval**

```sh
python -I -B scripts/run_chain.py apply "JOB/chain.json" --target "JOB/worktree"
```

- Expect at least one edit applied and `0 not`. Inspect the changed file.
- Add files, slices or lenses only after this check passes.

## Follow the tier rules

| Stage | Agents | Script check |
|---|---|---|
| `w1` readers | Lenses × slices | Confirms quoted words |
| `w2` writers | One per slice | Finds each `before` text exactly once |
| `w3` reviewers | Lenses × workflows | Counts accept, amend and reject |
| `w4` deciders | One per workflow | Rechecks edits and requires a report |

- Lens 1 checks the rules. Lens 2 checks file agreement for readers and usability for reviewers.
- Readers, writers and reviewers can partly fail while the chain continues. It then exits 6, and the next tier's packet names each failed agent.
- Every decider must succeed, or the script publishes no decisions.
- A workflow whose writers produced no edits starts no reviewer and no decider. Its `final/` report lists the writers' notes.

## Set the config

Config paths are relative to the config file. Command-line paths are relative to the current folder.

- Require `source_root`, `rules_file`, `workflows` and all four `tiers`.
- Write the rules file as numbered rules with the fixes allowed. It goes into every packet whole.
- Give each workflow a unique `name` using letters, digits or `_`.
- Use `files` for one slice or `slices` for a list of file lists. Entries can be files, folders or `*` globs that match only files.
- Keep each editable file in one workflow to avoid competing decisions.
- Give each tier a `model`, `jobs` of at least 1 and a positive `budget_usd` per agent.
- Set `lenses` to 1 or 2 for readers and reviewers. The default is 1.
- Set `effort` globally or per tier. The default is `low`.
- Keep `output` away from inputs. The default is `chain-out`.
- Set `target` and `editable` if needed. `editable` defaults to `[".md"]`.

## Choose options

The syntax is `run_chain.py {dry,run,apply} CONFIG [w1|w2|w3|w4]`. The stage defaults to `w1` and affects only `dry` and `run`.

| Option | Effect |
|---|---|
| `-h`, `--help` | Shows help |
| `--cap-usd N` | Sets the invocation cap, default 5 |
| `--over-cap-ok` | Permits a plan above the cap, needs explicit approval |
| `--live-index FOLDER` | Selects a live index, requires `--bridge` |
| `--bridge PATH` | Selects prefetch's `bridge.py`, requires `--live-index` |
| `--target FOLDER` | Overrides the config target for `apply` |
| `--launcher PATH` | Selects a custom launcher |
| `--launcher-overhead-usd N` | Sets custom launcher overhead per stage |

## Control cost

- The ceiling adds every scheduled agent's budget and one overhead per stage. It is not a price estimate.
- Each resumed run gets a new cap. Check `spend.jsonl` first.
- Treat unknown costs as unresolved, not zero.
- Agents mostly spend far less than their budget. In the run below the budgets came to 52.50 dollars and the spend to 4.92 dollars. Set each budget as the most you would accept one agent spending, then set the cap to match.

Measured once: a chain reviewed skill pages in three workflows, five slices each, against nine rules.

| Tier | Agents | Cost | Time |
|---|---:|---:|---:|
| Haiku readers | 30 | 0.19 dollars | 129 s |
| Sonnet writers | 15 | 1.57 dollars | 80 s |
| Opus reviewers | 6 | 1.21 dollars | 76 s |
| Fable deciders | 3 | 1.95 dollars | 90 s |
| In all | 54 | 4.92 dollars | about 6 minutes |

- All 78 picks that came back were confirmed on their line, and every one of the 54 agents answered.
- The deciders kept 60 edits. When applied, 52 fitted the files. For 8, the `before` text was no longer there exactly once.
- The cheap tier is where the breadth goes, and it costs least. The script checks between tiers are what make a cheap reader safe to use.

## Validate picks through a live bridge

By default, the script checks the snapshot. It accepts words on the named line, within three lines or in exactly one place in the file.

The optional bridge checks a window of up to three lines either side of the named line in a live [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) index. The chain does not search for Prefetch, so give both paths yourself.

- Replace `BRIDGE` with the full path to Prefetch's `bridge.py`. In a clone that is `skills/datasets-frontier-prefetch/scripts/bridge.py`.
- Replace `INDEX` with the live index folder that Prefetch holds open for `JOB/source`. It must hold the files at the same relative paths as `source_root`.

Test a known line first, without starting an agent.

```sh
python -I -B "BRIDGE" "INDEX" confirm GUIDE.md 1 "Choose the color for the status label"
```

- Continue only if the output starts with `CONFIRMED`. For an exact line, look for `on that exact line`. Prefetch 1.9.2 re-reads the source for confirmation. Restart an older holder or check the file directly after an edit that preserves size and modification time.
- Add `--live-index "INDEX" --bridge "BRIDGE"` to a run from `w1`. Later stages do not use it. The two options go together, and both paths must exist.
- Trust the bridge code first. It runs with your permissions.
- A dead index can stop the run with exit 5 after reader spending.

## Handle failures and retries

| Exit | Meaning |
|---|---|
| 0 | Command completed |
| 1 | `apply` skipped one or more edits |
| 2 | Invalid input, changed data or missing prerequisite |
| 3 | Over the cap, no agents started |
| 4 | Launcher failed, no answers succeeded or decisions were incomplete |
| 5 | Live index unavailable |
| 6 | Chain completed and `final/` is written, but one or more agents failed in this run. A later `run w2` that resumes after such a failure exits 0; the failure markers stay in its packets |

- Read `STOPPED.md` and the stage's `launch.log`. The chain does not retry stages itself.
- Reconcile any `in_flight` entry in `progress.json` with `spend.jsonl` before retrying.
- Check that the remaining approval covers the retry, then rerun the failed stage and everything after it.

```sh
python -I -B scripts/run_chain.py run "JOB/chain.json" w3 --cap-usd 1.70
```

- Restart from `w1` if sources, rules, workflows or `editable` change.
- Do not repeat `apply` on the same target. Some edits could apply twice. Use a fresh copy.

## Keep old results separate

- Each rerun moves replaced stages and `final/` into `previous/`.
- `apply` rejects archived, incomplete or hand-edited decisions.
- Use one run at a time per output folder.

## Use a custom launcher

- Pass a trusted Python script with `--launcher`, or set `RUN_CHAIN_LAUNCHER`. The option wins.
- Accept the arguments that `run_chain.py` passes to `run_oneshot.py`, except `--cap-usd`.
- Write `NAME.answer.md` files and `results.jsonl` rows with `packet`, `ok` and `cost_usd` to `--out-dir`.
- Enforce budgets inside the launcher. The chain cannot do that for you.
- Set overhead to 0 only for a verified offline stub. The default is US$0.05 per stage.
