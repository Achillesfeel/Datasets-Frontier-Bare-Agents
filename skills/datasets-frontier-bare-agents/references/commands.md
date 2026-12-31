# Commands

- Run Bare Agents commands from its skill folder. In the checkout, use `skills/datasets-frontier-bare-agents`. In an installation, use `skills/datasets-frontier-bare-agents` inside the plugin.
- Use `python` on Windows. Use `python3` on Linux or macOS if `python` is unavailable.
- Replace `WORK` with the full path to a fresh job folder outside the project and skill folders. Keep it private and outside any Git checkout: packets, answers and receipts hold source text.
- Replace `PROJECT` with the full project path. Quote paths that contain spaces.
- Treat models, amounts and widths below as examples.

## Know what needs authority

| Step | Starts Claude | Authority |
|---|---|---|
| `calibrate.py`, `synthesis_check.py` | No | Free |
| `run_oneshot.py --plan`, `workflow.py plan`, `workflow.py brief` and `check` without `--execute`, `run_chain.py dry` | No | Free |
| Prefetch packet building, `questions.py pack` and `check` | No | Free |
| `run_oneshot.py` without `--plan` | Yes, a probe then agents | Confirm the approved ceiling |
| `run_tool_worker.py` | Yes, possible skill discovery, a probe then agents | Check spend, tools and folders against approval |
| `workflow.py brief` or `check` with `--execute` and `--cap-usd` | Yes, a probe then one call | Check the scope and total ceiling |
| `workflow.py run` with `--execute` and `--cap-usd` | Yes | Check the scope and total ceiling |
| `run_chain.py run` | Yes | Check the data, models, agent count and ceiling. See [chains](chains.md) |

- `run_tool_worker.py` has no `--plan` or `--cap-usd`. A valid launch starts immediately. For `--skill`, [budget for discovery](#add-skills) beyond the printed worker and probe estimate.
- Budgets are CLI limits, not a final bill. Check reported usage separately.

## Start with one free plan

```sh
python -I -B scripts/run_oneshot.py --prompt-file "WORK/steps.md" --packet "WORK/packet.md" --model sonnet --effort medium --budget-usd 0.70 --cap-usd 0.75 --plan
```

- The plan writes nothing. It prints the model, packet count, jobs, prompt bytes, oversize packets, ceiling and any count to confirm.
- From 2.8.13 the plan also prints `packet_names` and `warnings`. A warning names a packet that is the prompt file, may be a brief (`brief*` or `steps*`), or is the wider packet (`NAME.wide.md`) of another packet in the same folder. A warning leaves nothing out: move the file, or the launch sends it and pays for it. A launch prints the same warnings on standard error.
- The ceiling is packets times `--budget-usd`, plus US$0.05 for the probe.
- Exit 0 means the inputs fit the checks. It does not predict a good answer.
- Exit 10 means at least one packet is too large. Split it.
- Remove only `--plan` once you have approval. Judge that one answer before adding packets.

For multi-stage jobs, build `JOB.json` from the [examples](../examples/README.md) and read [workflows](workflows.md).

```sh
python -I -B scripts/workflow.py plan "WORK/JOB.json"
```

- Execution uses `run` in place of `plan`. It also needs `--execute` and a `--cap-usd` at or above the planned `ceiling_usd`.
- The total covers writers, model checks, possible retries and one probe per batch.
- After a stop, set a fresh `output` and add `--reuse PRIOR_OUTPUT` to `plan` and `run`. Finished stages with unchanged inputs are not paid again. See [Resume after a stop](workflows.md#resume-after-a-stop).

## Choose a width

```sh
python -I -B scripts/calibrate.py
python -I -B scripts/calibrate.py --volume low --kind no-tools
```

- The first command prints JSON with `agents_at_once`, `no_tools_at_once` and `notes`.
- `--volume low`, `middle` or `upper` prints one number for `--jobs`, never above 16.
- `--kind` takes `doers` (default) or `no-tools` and affects only `--volume`.
- `--no-probe` skips a free processor timing test of about six seconds. It is not the paid probe.
- Battery saver, slow cores under load and low free memory reduce the settings.
- The script cannot see your plan's usage limit. Start low.

## Choose a timeout

Set `--timeout` from how long good runs of that kind really take. In seconds, from 25,704 recorded one-shots and 8,960 earlier runs for the doers. A range covers the effort levels:

| Kind and model | Half finish within | 95 in 100 within | 99 in 100 within | A sensible limit |
|---|---:|---:|---:|---:|
| One-shot, Haiku or Sonnet | 6 to 15 | 11 to 28 | 17 to 45 | 900 (the default) |
| One-shot, Opus | 7 to 55 | 35 to 102 | 74 to 140 | 900 (the default) |
| One-shot, Fable | 24 to 205 | 112 to 430 | 193 to 480 | 900 (the default) |
| Haiku doer | 69 | 182 | 1,061 | 1,200 |
| Sonnet doer, medium | 222 | 1,650 | 2,229 | 2,700 (the default) |
| Sonnet doer, high | 104 | 684 | 4,253 | 4,500 |
| Opus doer, high | 234 | 2,099 | 3,274 | 3,600 |
| Opus doer, extra high | 1,211 | 3,464 | 5,799 | 6,000 |

A limit far above these only lengthens the wait when an agent hangs: 42 recorded runs sat until a limit of 1,200 to 2,400 seconds ended them.

## Choose a budget

Set `--budget-usd` from the packet's size. A one-shot can incur charges and hit its limit before producing a complete answer. Check the receipt and any partial output before retrying. Budget stops accounted for 117 of 170 failures in 39,082 recorded one-shots and cost US$80. One project lost 47 of 50 packets of about 1 MB to a budget near US$0.25.

Each figure covers 99 of 100 good answers, rounded up. Prices are from December 2026, mostly at medium effort. Allow more for long answers or high effort.

| Packet | Haiku | Sonnet | Opus | Fable |
|---|---:|---:|---:|---:|
| Under 20 kB | $0.01 | $0.10 | $0.20 | $0.60 |
| 20 to 50 kB | $0.01 | $0.20 | $0.40 | $1.10 |
| 50 to 100 kB | $0.01 | $0.40 | $0.70 | $2.30 |
| 100 to 250 kB | not enough runs | $0.60 | $1.00 | $2.30 |
| 250 to 600 kB | not enough runs | $1.00 | not enough runs | not enough runs |

One-shots stopped paying for a prompt cache in 2.8.0, and these figures come from runs before that, so they are on the high side. Use them until you have figures from newer runs.

The budget is a ceiling, not the price: half of the Opus answers from 20 to 50 kB cost under 15 US cents.

## Run one-shot agents

One-shots get one prompt and one packet without tools. The launcher requests one turn, but a reply can use more.

```sh
python -I -B scripts/run_oneshot.py --prompt-file "WORK/steps.md" --packets-dir "WORK/packets" --glob "*.md" --out-dir "WORK/answers" --model haiku --jobs 3 --budget-usd 0.50 --cap-usd 1.55 --contract --plan
```

This cap fits up to three packets.

- `--prompt-file`, `--model` and `--budget-usd` are required. One prompt file serves the whole batch: there is no per-packet question. When each packet needs its own question, either run one launch per question with `--packet`, or send copies of the packets with the question added and keep the originals. A Prefetch `job_packet.py` packet that you edit no longer matches `packet_sha256` in its `manifest.json`, so check answers against the original.
- Choose `--packet FILE`, which you can repeat, or `--packets-dir`. `--glob` defaults to `*.md`. Every file the glob matches in that folder is sent as one paid agent each, the prompt file, a brief and a wider packet included. Only an earlier run's answers and logs are left out. Keep the packets in a folder of their own.
- `--effort` is optional.
- `--jobs` takes 1 to 16 and is required for more than one packet.
- With more than 10 packets, add `--confirm-count N`. N is the full packet count: 14 for 14 packets. A plan does not need it.
- `--cap-usd` refuses a batch over the limit before any probe.
- `--max-output-tokens` defaults to 32,000.
- `--timeout` defaults to 900 seconds per agent. The probe gets the same limit, at most 300 seconds.
- `--out-dir` defaults to `answers` beside the first packet. One run at a time may use it: a second is refused with exit 5 before it spends. `run.lock` stays in the folder and does no harm.
- `--pass-env NAME` passes one more environment variable. Repeat it as needed.
- Prompt caching is off, because an agent that answers in one turn never reads its cache back. An answer longer than `--max-output-tokens` takes another turn, which then pays for the whole packet again at the plain price: raise the limit for long answers. To turn it on, set `DISABLE_PROMPT_CACHING=0` and add `--pass-env DISABLE_PROMPT_CACHING`.

### Use the contract

- `--contract` requires one JSON object with `status`, `answer`, `evidence`, `proposed_edits`, `missing_context` and `uncertainties`.
- Valid statuses are `complete`, `needs_context` and `cannot_answer`. All three can exit 0.
- A `complete` answer can still list `missing_context`. Read it before you rely on the answer: a reader cannot rule out what its packet left out, so "not covered" or "not used" means only "not in this packet". From 2.8.13 the row records the count as `contract.missing_context`, and the summary says how many complete answers have one.
- A cited file missing from the packet raises a warning, not a failure.
- When the latest matching `results.jsonl` receipt shows a successful run and an accepted `needs_context` contract, keep `NAME.answer.md` in its run folder. Build one wider packet with Prefetch's `packet.py --for slice --missing-from NAME.answer.md` and the same `--root` and `--brief`. Once it builds successfully, give the new packet to a fresh agent. Do not start a third pass.
- Contract mode rejects duplicate keys, non-finite numbers, excessive nesting and prose outside a single JSON object. One complete JSON code fence is accepted with a warning.
- When the strict parse fails but the answer holds exactly one JSON object that passes the contract, the row stays failed with `"recoverable": true` in its contract result, and the object is saved as `<packet name>.recovered.json`. Check it before paying for a rerun.
- `--accept-embedded-json` (with `--contract` only) accepts such an answer: the row is ok, marked `"recovered": true`, with a warning. Zero or two or more objects are never accepted.
- Never use `--contract` for grouped questions. They return an array, so the launcher refuses the pair with exit 2 before it spends anything.

### Read the receipts

- The probe must load at most 3,000 tokens. Its usage goes to `probes.jsonl`.
- `results.jsonl` gains one row per attempted packet, with tokens, cost, seconds, stop reason, contract result and any error. From 2.8.13 each row also says what it is about: `packet_path`, `answer_name`, `prompt_sha256` and, when the answer was written, `answer_sha256` beside `answer_bytes`. Prefetch uses them to refuse an answer that was changed after its run.
- After a usage limit, each packet that never started gets a row with `"ok": false` and the error `not started: usage limit`. Check other failed rows for recoverable answers. Retry only unfinished work within the remaining approval.
- The answer for `batch-0001.md` goes to `batch-0001.answer.md`. Duplicate names gain a folder name or number.
- A failed row can still have a partial answer file. Check `"ok": true` first. When a finished answer cannot be moved into place, the row names the `.part` file that holds it. If the error starts with `cannot write the answer`, rename that file to use it, and check a `--contract` answer yourself first. After any other error the text may be cut off.
- A timeout leaves the cost unknown.
- A timeout, Ctrl+C or launcher exit stops each agent's whole process tree, the probe included. After Ctrl+C no further packet is sent.
- The launcher warns above 1.3 MB and does not send a prompt above 2.4 MB.
- Measured: Haiku found 99 of 100 planted markers in packs from 0.5 to 2.3 MB of code, in 12 to 30 seconds each. Twelve of sixteen 2 MB packs of run notes were refused as too long (about 1.1 to 1.27 million tokens). Split in two, about 0.5 to 0.64 million tokens each, all 24 were read.
- Both JSONL files append. Use a fresh `--out-dir` per launch. For grouped questions use one launch per job. Receipts from 2.8.12 and earlier identify answers by name, without digests. For those, Prefetch requires a successful last attempt and exactly one matching success, and says that it matched by name only. Receipts from 2.8.13 carry the digests, and Prefetch checks them. Keep completed work and use a new job for any approved retry. See [check and retry](#check-and-retry).

## Run doers

Give each doer a fresh, isolated folder with only the job’s inputs. Start with one folder and the fewest tools. Check for existing files and settings before using [`--skill`](#add-skills).

For jobs that need Git history, separate worktrees of one isolated clone can share that history. In one run, 390 full copies used 20 GB. To create a new worktree within scope, use `git -C "CLONE" worktree add --detach "FOLDER" COMMIT` with a fresh absolute path and a verified revision.

Record the base, diffs, untracked work and receipts. Check ignored files for work or evidence worth keeping. Verify that you can recover what you’re keeping before cleanup. Get specific permission for publishing or removing anything.

Before a worktree goes, commit its changes on a named branch, with a different name for each folder: `git -C "FOLDER" switch -c wave/NAME`, then add and commit the changed files. Copy its `result.json` and `stderr.txt` to a folder of its own under `WORK`. `git worktree remove --force` also drops the folder's own `.claude/` and any uncommitted change. A commit left on a detached HEAD can become difficult to find after the worktree goes. Even a named branch may exist only in the temporary clone. Before removing that clone, verify that the commits you want to keep are reachable in the repository you’re keeping.

The next command starts Claude immediately. For this example, allow US$1.20 for one worker and one probe at US$0.60 each. Use it only within approval.

```sh
python -I -B scripts/run_tool_worker.py --prompt-file "WORK/task.md" --dirs "WORK/one" --model sonnet --effort medium --tools Read,Edit,Write --budget-usd 0.60 --max-turns 40 --timeout 2700 --jobs 1 --out "WORK/live.jsonl"
```

- `--prompt-file`, `--dirs`, `--model`, `--tools`, `--budget-usd` and `--jobs` are required.
- `{DIR}` and `{NAME}` in the task become the folder's path and name.
- List each folder if your shell does not expand wildcards.
- With more than 10 folders, add `--confirm-count N`. N is the full folder count: 14 for 14 folders.
- `--effort` is optional. `--max-turns` defaults to 100 and `--timeout` to 2,700 seconds. The probe gets the same limit, at most 300 seconds.
- `--pulse-seconds` defaults to 120, accepts up to 3,600 and turns off at 0.
- `--out` appends one row per worker. Create its parent folder first. The launcher opens it before copying skills, discovery or the paid probe.
- `--pass-env NAME` passes one more variable. The session's own variables never pass.

### Keep the guards

- Permission checks stay on. The launcher allows the tools you name without another prompt and adds `Skill` when skills are on.
- The `permissions.deny` rules in your user settings apply to every tool worker, along with your `PreToolUse` hooks. Allow and ask rules are not carried.
- An `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in your environment is passed to workers, which use it ahead of a subscription sign-in and can read it from their shell. The launcher warns you.
- The launcher passes your `PreToolUse` hooks to every worker and prints the group count. Stop if it reports none when you expect some.
- A copied folder is not a sandbox. Tools such as Bash can reach outside it.
- A doer that starts another launcher spends outside its own cap. Approve and cap that launch separately. See [skilled agents](skilled-agents.md).
- A timeout, normal interruption or launcher exit stops each worker's process tree, the probe included. After a forced kill on Linux or macOS, check for leftover processes.
- Workers set `BARE_AGENTS_WORKER=1`. Keep existing guards in place. If a guard requires a first step, include that authorised step in the task. Report a refusal you cannot resolve within scope.

### Add skills

- `--skills on` loads each folder's `.claude/skills/`. The default is `off`.
- With `--skill FOLDER`, use fresh worker folders. The launcher replaces any same-name `.claude/skills/<name>` before copying the skill. Repeat the flag to include more skills.
- It can clear an existing off switch in the job’s `.claude/settings.json` before discovery. After every list passes, it disables other listed skills there. Changes can persist after a failure.
- Discovery starts Claude Code to read each skill list before the probe. It allows 120 seconds per read, at most four at once and no more than `--jobs`. Eligible siblings with identical `.claude` contents can share a read. Folders with their own `.git` get separate reads.
- A model call may already be under way when the launcher stops discovery. The printed estimate and usage receipts exclude those calls. For N folders, reserve N worker budgets plus one probe budget, then another N budgets for `--skill` discovery. Each budget uses `--budget-usd`. The launcher enforces no total cap.
- Working folders cannot sit inside each other when skills are on, or overlap a skill source.
- A skilled launch excludes the memory files and `.claude/rules` folders it finds above the job. This does not remove instructions in the job itself.

### Read doer receipts

- The launcher uses invocation order when recorded and falls back to the order of tool results. For a result-only reply it can check the matching run. If only denials and a turn count are available, it counts the reported denials and estimates the other calls from turns.
- The probe must load at most 12,000 tokens, or 15,000 with skills on.
- Each finished worker writes `result.json` and `stderr.txt` in its folder.
- `--out` rows hold status, turns, report, cost, models, tool calls and refusals.
- `model_swap` lists each time the CLI swapped the model after a safeguards stop: `from`, `to` and `why`. A row that has it is not `ok`, and its error names both models. One-shot rows carry it too.
- `answer_form` says where the report's one JSON object is: `whole`, `fence`, `embedded` (inside prose) or `null`. It does not change `ok`.
- With `--json-answer` each row also holds the parsed object as `answer`. `answer_recovered` is `true` when a fence or prose around it was left out, and `answer_note` gives the count of characters dropped. Zero or several objects give no `answer`.
- Check `refused` even on an `"ok": true` row. With `refusals_inferred: true`, recovery is an estimate. Verify the work itself before relying on it.
- Check the diff, new files and tests yourself. `"ok": true` does not prove the work is right.

These items lack a full receipt.

- Skill discovery has no usage receipt.
- The doer probe prints its cost to stderr but writes no file row.
- A timed-out doer has an unknown cost. Its `result.json` is rewritten with `"timed_out": true` and no report; what it wrote before the stop is kept as `partial_text`, with its `session_id` and models.
- A doer folder that never started has no row. A one-shot packet skipped after a usage limit has one.

## Control a wide wave

Read [wide waves](wide-waves.md) first. Prove one folder before you widen. This example starts three workers and one probe. Allow US$2.40 before running it within approval.

```sh
python -I -B scripts/run_tool_worker.py --prompt-file "WORK/task.md" --dirs "WORK/a" "WORK/b" "WORK/c" --model sonnet --tools Read,Edit,Write --budget-usd 0.60 --jobs 2 --key-file KEY.txt --per-key 1 --control "WORK/wave.json" --out "WORK/wave.jsonl"
```

- `--key-file NAME` names a file in each folder. Its first line is that folder's key. A key is a group label, not an API key. Folders with the same first line share a key. A folder without the file is its own key.
- `--per-key` limits running workers that share a key and needs `--key-file`.
- `--control` reads a JSON file about once a second. Its values override the launch flags.

```json
{"jobs": 2, "per_key": 1, "stagger": 2, "pause": false}
```

- `jobs` takes 1 to 16. `per_key` takes 1 or more.
- `stagger` takes 0 to 3,600 seconds between starts.
- `pause` stops new starts while running workers finish. Set it to `false` to continue.
- A good change prints one `control` line and never stops a running worker.
- A missing file or bad value prints a warning and keeps the last good values.

## Check final claims

```sh
python -I -B scripts/synthesis_check.py "WORK/FINDERS.json" "WORK/SYNTHESIS.json"
```

- The script compares row IDs, locations and literal values. The claim's words are not read.
- It never opens cited files. Read each claim against its source.
- Exit 0 means the fields agree, 1 means findings and 2 means an input error.
- See [synthesis](synthesis.md) for the row format.
- Use [`bridge_batch.py`](../scripts/bridge_batch.py) to ask Prefetch's live index several things in one run. It launches no paid reader. A meaning search can reload the local embedding model. See [checking a finding](full-guide.md#checking-a-finding) for the command.

## Grouped questions

Group short, independent questions about one project. Keep different permissions, unrelated clients and conflicting tasks apart. Use one question per reader when you need independent judgement.

Run these two free commands from the [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) skill folder, `../Datasets-Frontier-Prefetch/skills/datasets-frontier-prefetch` relative to the Bare Agents repository root. Resolve that path before changing folders. Check every packet row before continuing.

```sh
python -I -B scripts/meaning_packet.py --root "PROJECT/src" --reports-dir "WORK/reports" --out-dir "WORK/packets" --keywords-only --code-first --max-bytes 8000 --wide-bytes 24000
python -I -B scripts/questions.py pack "WORK/packets" "WORK/job" --size 4
```

Run the free plan from the Bare Agents skill folder. This cap fits up to six readers.

```sh
python -I -B scripts/run_oneshot.py --prompt-file "WORK/job/steps.txt" --packets-dir "WORK/job/in" --out-dir "WORK/job/out" --model claude-opus-5-6 --effort low --jobs 4 --budget-usd 0.70 --cap-usd 4.25 --plan
```

- Include the possible second pass and its probe in the approved job budget: ask for the first-pass ceiling plus a named second-pass allowance. If the second-pass plan prints a ceiling above that allowance, stop and ask again.
- After approval, remove only `--plan`. Add `--confirm-count` if the plan gives a count.
- Check the exit code and rows before you use any answer.

### Check and retry

Run the check from the Prefetch skill folder. Run the second command only when the check reports missing context. Use a shell that writes redirected output as UTF-8.

```sh
python -I -B scripts/questions.py check "WORK/packets" "WORK/job" --root "PROJECT/src" > "WORK/checked.json"
python -I -B scripts/questions.py pack "WORK/packets/wide" "WORK/second" --retry "WORK/checked.json"
```

- The check compares quotes with the packet and current project. A match confirms text, not the conclusion.
- Plan the retry separately with `WORK/second` in place of `WORK/job`.
- Check it from the Prefetch skill folder with `python -I -B scripts/questions.py check "WORK/packets/wide" "WORK/second" --root "PROJECT/src" > "WORK/checked-second.json"`, then stop. Do not start a third pass.
- Inspect the source yourself for invalid rows.
- A second pass can cost more than individual reads.
- Keep the original reports, packets and answers.

## Recover from failures

| Exit | Meaning | Action |
|---|---|---|
| 0 | Every agent finished its launcher checks | Judge the work |
| 2 | Bad option or input, cap exceeded, or unconfirmed one-shot count | Fix the named input |
| 4 | Unreadable doer prompt, output file failed to open, or `--per-key` without `--key-file` | Fix the input |
| 5 | No `claude` on PATH, another one-shot run using the answers folder, or a doer folder, count or skill discovery problem | Read the message, then fix it |
| 10 | An agent failed, or a plan found an oversize packet | Rerun only failed work, or split the packet |
| 11 | A usage, rate or model limit, read from stderr or the CLI's error events and never from an answer, stopped new starts | Wait or choose an approved model, then run unfinished work |
| 12 | The probe failed or loaded too much | Fix the login or find the extra context |
| 129 or 143 | A hang-up or stop signal ended a doer launch on Linux or macOS | Check rows, then run unfinished folders |

- No launcher here has `--resume`. List unfinished packets or folders yourself. A one-shot launch never skips a packet that already has an answer: in the same `--out-dir` it pays again. From 2.8.13 the earlier answer is set aside under a `.part` name while the new attempt runs. A good new answer replaces it. A failed attempt leaves it there, and the row names it as `earlier_answer`. After a pilot, launch only the packets that are left, with `--packet` or from a folder that holds only those, into a fresh `--out-dir`. For `workflow.py`, set a fresh `output` and use `--reuse PRIOR_OUTPUT` instead. See [Resume after a stop](workflows.md#resume-after-a-stop).
- Inspect a failed doer's partial edits before you rerun it. Prefer a fresh copy.
- Allow for another probe and any `--skill` discovery before each authorised retry.
- `calibrate.py` exits 0, or 2 for a bad option.
- `bridge_batch.py` exits 0 after processing the list, even if individual rows say `REFUSED`. Check every row. Exit 2 means invalid arguments or a bad request file. Exit 3 means the index is offline.
- `run_chain.py` has separate exit codes. See [chains](chains.md).
