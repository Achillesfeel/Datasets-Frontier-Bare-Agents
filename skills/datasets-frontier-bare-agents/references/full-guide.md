# Bare Agents operations

Start with the [short guide](../SKILL.md). Before each launch, add the most it can cost to what this job has already spent. Count the full budget of any agent that is still running or whose cost is unknown. The total must stay within the spend the user approved for this job. A budget is a ceiling, not a target. Plan the smallest trial that can show whether the approach works, before you widen it.

- One known file or a mechanical answer usually needs no worker.
- A one-shot receives one prompt plus one packet. It gets no tools. The CLI can add turns of its own to finish a long answer. `cost_usd` in the packet's row covers them.
- A doer works in a fresh folder with the tools it needs and an optional task skill. It can inspect missing context or edit its own copy. The folder is not a sandbox. Keep a way back.
- A [workflow](workflows.md) requests independent proposals on a Prefetch snapshot and checks them before selection. A [chain](chains.md) passes files through four tiers of one-shots, with a script check between tiers. Neither applies a proposal by itself.
- Before any launch, check the packet and check that the user allows this login to be used. Keep scopes separate and exclude secrets. Do not infer safe context size from bytes alone. Read command limits in [commands](commands.md).

## Checking a finding

Use exact quotations and fresh lines. A quote proves location only. A summary is not evidence. Have one-shots hand back `PICK | path | line | exact words | why`, and let a script confirm every pick before a dearer model sees it. Given a live index, `run_chain.py` confirms every pick this way. Ask the live [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) bridge for one line or pass several requests in one batch.

```sh
python -I -B "<prefetch skill>/scripts/bridge.py" "<index>" confirm "<path>" "<line>" "exact words"
python -I -B scripts/bridge_batch.py --bridge "<prefetch skill>/scripts/bridge.py" "<index>" "<work>/asks.json"
```

- Run both from the Bare Agents skill folder. Neither searches for Prefetch.
- `<prefetch skill>` is the full path to `../Datasets-Frontier-Prefetch/skills/datasets-frontier-prefetch` relative to the Bare Agents repository root, or `skills/datasets-frontier-prefetch` inside the installed plugin.
- `<index>` is the full path to `LANE/index`, made by Prefetch's `lane.py open`. `<path>` is relative to the folder that lane was opened on, so open it on the same `--root` the packets used.
- `<line>` is the number of the line that holds the exact words, such as `12`. Count it in the `<path>` file as it is on disk now: confirm reads the current file, not the index.
- `<work>/asks.json` is a JSON list of read-only requests, such as the one below. The batch takes `confirm`, `lines`, `find`, `ask` and `copies`.

```json
[{"do": "confirm", "path": "src/a.py", "line": 12, "quote": "words copied from that line"}]
```

The batch prints one part per request. A malformed or refused request shows `REFUSED` and the rest continue. It exits 3 when the index is not live.

Send the whole list in one turn. In one trial, batching reduced the judge's turns from 97 to 33 and runtime from 502 to 281 seconds. The judge cost rose from 47 to 61 cents.

Use [synthesis checks](synthesis.md) for structured claims. Test any changed behaviour in an isolated copy. The checker must be independent of the proposal.

## How many at once

```bash
python -I -B scripts/calibrate.py                 # the reading and three settings, as JSON
python -I -B scripts/calibrate.py --volume middle # one number for --jobs (--kind no-tools for one-shots)
```

It gives three settings, **low**, **middle** and **upper**. Use middle only when receipts from an earlier run on this login show that agents have run on this Claude subscription. Without them use low, because the script cannot see its usage limit. Use upper only after reading [wide waves](wide-waves.md). Put your pick on the launch card below and carry on. One launch runs at most 16 at once (`--jobs` 1 to 16), and `--volume` never prints more. Widen or narrow a running doer wave with `--control`.

## Rules for every wave

- **The load check.** Before starting workers the launcher runs a paid probe. The probe limit is 3,000 tokens for one-shots, 12,000 for doers and 15,000 for skilled doers. Exceeding it gives exit 12. With `--skill`, discovery runs first and can already have incurred costs.
- **Fan out with these launchers, not the Agent tool**, whose subagents carry the full context: about 43,000 tokens before they read the task. A one-shot starts at about 660, and a doer at about 3,900 with three tools or 8,600 with one skill. If blocked, report the actual cause and preserve the completed work.
- **Tools are granted by name**, so permission checks stay on. Never pass `--dangerously-skip-permissions`. Give agents that run code a shell, or label their results "unrun".
- **Check before you launch.** See what is already running and what earlier readers produced. When told to stop launching, consolidate and list the remaining gaps.
- **Check the inputs are not empty** before you fire, because a batch can report "finished" on empty files.
- **Keep the chat that owns a running wave open**, and start waves from a terminal, not a hidden process. An orphaned wave's shells open windows.
- **Stopping a chat's shell may not stop its launcher**, which can go on spending up to its cap. Before you say a wave has ended, check that no `run_oneshot.py`, `run_tool_worker.py`, `run_chain.py` or `workflow.py` of yours is left, and stop it by its process id.
- **The user's guard hooks go with every doer.** The launcher prints how many.
- **Agents spend the user's plan, on the login `CLAUDE_CONFIG_DIR` names**, or Claude Code's default login when it is unset, unless an API credential is configured: that takes precedence over subscription access. Put the login or credential that will pay on the launch card. **Check the approved account and billing method.** After exit 11, stop and check remaining authority before retrying any unfinished work. `--key-file` and `--per-key` limit simultaneous workers by project, independently of billing.
- **A lane for a large run.** The chat that conducts it may open a lane first with prefetch's `lane.py`, and close it after the last confirm call of the run's final checking pass has returned. The agents inside do not use it.

Before you start any agents, fill in this launch card and show it to the user.

`login · model · effort · how many agents · how many at once · kind and tools · own folder · writes only in · may start agents · stops when · budget per agent · cap for the whole run`

For N doers, reserve N worker budgets and one probe budget. With `--skill`, reserve up to N more budgets for discovery. Each uses `--budget-usd`. The printed estimate excludes discovery, which has no usage receipt. Doers have no combined cap flag.

## Run it

See [commands](commands.md) for every flag, output and exit code.

1. **Pack.** Use [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) once per batch. `packet.py --for slice` gives each unit its code, callers and tests. `--for job` adds available docs and history. Cut the work into units that make sense alone. Use `--list-file` to prepare a packet per unit, and write the packets into a folder that holds nothing else: with `--packets-dir`, every `*.md` there is one paid agent, a brief or a wider packet (`NAME.wide.md`) included. Only an earlier run's answers are left out. Reuse suitable numbered packets. Compute any lookup many agents need once, by script. Give each doer a fresh, isolated copy of the files it needs. For jobs that need Git history, see [worktrees](commands.md#run-doers).
2. **Write the prompt.** A bare agent cannot ask. Say what the material is, the steps, what a change must keep, and exactly what to hand back. Tell each worker to write one proposal file.
   End each reader packet by restating the task. Keep the packet small and set an answer length. A budget stop can leave a partial answer and still incur charges.
   For a doer, also name the files it must not touch, and when it must stop and report `BLOCKED` instead of guessing. It stops when a file it needs is missing, the task clashes with what it must not touch, or it cannot check success. Ask for a report that gives status (done, partial or `BLOCKED`), files changed, each check it ran with its last line of output, each decision it took and why, and what is left. Then you check its claims instead of trusting them.
   If a guard hook needs a first step before any tool call (a read of the memory file, for example), start a doer's prompt with that step, as your own instruction. A doer does not obey a hook's message, and the launcher reports a doer whose every call was refused as failed. It does not add the step for you.
3. **Launch** approved one-shots with `run_oneshot.py` or doers with `run_tool_worker.py`. Set the model, `--jobs` and [`--budget-usd`](commands.md#choose-a-budget). Use `--cap-usd` for the one-shot batch. For doers, include the probe and any [skill discovery](commands.md#add-skills) in the allowance above. A named skill can replace a same-name copy and change project settings in the worker folder.
4. **Check the work.** In a separate clean copy of the same base, apply only the proposed changes for review and run the relevant tests. Keep the original project settings in the test copy. Leave the worker’s files and receipts intact.
   For a checking wave, plant 1 false row in every packet and match each quote against the evidence only, never the claim. Measured 17 Dec 2026: 5 of 5 Sonnet and Opus checkers caught the plant. 3 of 4 Haiku at low effort did, and the one that missed quoted the claims back as evidence.
   Where no script can judge a row, pair each finder with a checker agent that confirms its rows. In one run Sonnet confirmers corrected many of the Sonnet finders' rows.
   Review overlapping proposals together. Integrate only authorised changes, checking each result before accepting the next.

For doers, add these prompt lines where they apply.

- Write the report as you go.
- Give every long command a time limit.
- On Windows use forward slashes.
- Run only the tests that cover your change.
- For a repository review, use read-only commands such as `git --no-optional-locks -C "PROJECT" status --short`. Respect ownership warnings and check any remote access is authorised. Read GitHub only through `gh api` GET calls, `gh repo view`, `gh pr list` and `gh pr view`.

Read page images with many short readers holding a few images each. A reader that sees "media removed" stops and reports rather than re-reading. Stop any reader that loops on it.

While agents run, keep working: re-test the results that have landed, check the agents' claims by hand, prepare the next stage and give short status lines. An idle gap costs a re-read.

A doer with `--tools Bash,Read,Write --skill "PREFETCH_SKILL"` can coordinate readers. Give the full skill path, the permitted `run_oneshot.py` command, the maximum batches and a time limit. It builds packets and collects a table of results. For a `needs_context` reply under `--contract`, follow the [receipt check](commands.md#use-the-contract) before using `packet.py --for slice --missing-from NAME.answer.md`. Plain feedback can guide a manually prepared packet. Allow at most one approved retry. Child launches spend outside the doer's budget. Include the doer, discovery, every probe and all reader batches in the approved total and state those limits in its brief. Name in its brief the one launcher it may call, and tell it to do each step with one script: nothing in the launchers limits how many batches it starts.

## Which model for which job

### Start from these measurements

One-shots on the same 12 repair jobs, 36 runs in each cell, marked by tests the models never saw:

| Model | Precise request | Vague request | Cost of one correct answer, precise |
|---|---:|---:|---:|
| Haiku 5.5 | 75% | 19% | 0.4 US cents |
| Sonnet 5.5 | 86% | 44% | 2.3 US cents |
| Opus 5.6 | 92% | 58% | 7.5 US cents |

- With a precise request and a check you trust, start with Haiku and move up only when the check fails. The gaps between models on precise requests could be chance: 12 jobs are few.
- With a vague request, fix the request first. No model here made up for it.
- Send a complete packet to a one-shot before you give an agent tools. Opus with file tools scored the same 92% on precise requests at 1.6 to 1.9 times the cost. That leaves out a memory file those workers carried, which workers no longer load.
- To judge one small change, ask Haiku for a first opinion. On 8 problems it rejected 46 of 48 faulty versions, Sonnet 42 and Opus 48, and none rejected a sound one. Haiku cost 0.15 US cents a review and Opus 2.7.
- Behind a check that already passes, a second reviewer finds little. Fable objected to 17 of 677 such Opus patches, about 13 dollars for each objection. All 17 passed after one repair. Buy that review when a wrong patch is costly.

Tool workers cost more the longer they run, because each turn re-reads the last. Average cost of a run, by turns, from 9,474 runs on mixed jobs:

| Model | 1 to 6 | 7 to 12 | 13 to 25 | 26 or more |
|---|---:|---:|---:|---:|
| Sonnet | $0.15 | $0.17 | $0.25 | $1.08 |
| Opus | $0.14 | $0.26 | $0.70 | $4.08 |
| Fable | $0.35 | $0.65 | $2.75 | $14.54 |

Split work that would pass 25 turns.

### Jobs that worked

Each row was measured once on a real job. Treat it as a starting point.

| Use it for | Best value | Evidence |
|---|---|---|
| One small fix, built and judged | [`build-review`](workflows.md#choose-a-recipe) on a `--for slice` packet: Sonnet builds, Opus reviews | 26 US cents and 44 seconds. The fix held on 20,000 test cases neither agent saw. The first check was wrong and stopped it, and `--reuse` kept the paid build |
| Finding the code for a report that names no file | A doer with only the Prefetch skill builds meaning packets, fires Haiku one-shots and sends a wider packet to any that answer "not in packet". When you copy this, send it only once, and for `needs_context` too, as [Run it](#run-it) says | 11 of 12 placed, none wrong, five turns, about two minutes |
| Summarising or judging folders and documents | Haiku one-shots on folder packets | Three summarised folders of 26,000 to 90,000 files in under a minute each, 0.43 dollars in all. A summary is a lead, not proof |
| Writing tests or code from a pack of files | One strong one-shot, a script that runs its answer, a second pass with what the script found | On Fable, tests scored by 71 planted faults caught 71 of 71 for 6.32 dollars. The same job with tools and two skills caught 70 for 7.01 dollars |
| Hunting bugs across projects | Opus or Fable one-shots write a failing test per bug, and a script runs them | 75 of 84 reported bugs reproduced. Keep only what a script reproduced |
| Fixing known bugs at volume | Haiku doers with `Bash,Read,Write`, a code packet and a project copy each | 53 of 55 passed a hidden test and the project's full check |
| One known bug per agent | One brief per unit, naming the exact issue, beats one big prompt | Haiku fixed all 15 for 0.06 dollars and Sonnet for 0.72 dollars |
| Deep work: whole reviews, adversarial reviews, hard builds | Opus bare agents at high effort, run wide | Running them wide saves wall-clock time |
| Live-testing skills or "it works" claims | Sonnet doers with the skill under test | Doers run the thing. A read-only review does not |
| Sorting a huge pile of notes | Haiku one-shots read it in packs, a script confirms every pick, Sonnet judges the confirmed, Opus builds the script that acts | 28 MB read for about 18 dollars, 57 picks confirmed in 0.6 s |
| A chain of one-shots across models | [`run_chain.py`](chains.md) | 54 agents in about 6 minutes for 4.92 dollars |

- Use Opus and Fable to find bugs and Haiku or Sonnet to locate and fix them.
- For synthesis that is mostly reading, prefer Sonnet.
- Use medium or high effort for judgement. For a Haiku one-shot that only extracts or lists, use low. On the same eight extraction packets, Haiku at low effort took 30% less time and cost 60% less than medium. It matched 97% of quotes to the named line, against 98% at medium.
- Long autonomous work you hand off whole goes to a doer on Opus or Fable. Sonnet tends to stop at boundary choices and wait for direction, which runs up usage (seen in use, not measured).
- Long work that needs continuity runs best as a normal interactive chat.

## When an agent does not come back

- A timed-out agent has unknown cost. Reserve its full budget until the cost is known.
- Inspect the run's own receipts and failed stage before rerunning. Avoid browsing unrelated sessions.
- Read its own transcript under the login's `projects/` folder. The last tool call with no result is what it waited on.
- A doer row with `"ok": false` and "every tool call was refused" ran under a guard hook that refused each call. Read the hook's message in the `tool_result` of its transcript, give the doer the step it asks for, then rerun that folder.
- If several agents go silent at once and none is waiting on a command, suspect a usage or rate limit. Follow the usage-limit rule in [Rules for every wave](#rules-for-every-wave).

## References

- [Commands](commands.md) lists every flag, output and exit code, with examples.
- [Skilled agents](skilled-agents.md) covers giving a doer skills, the tools each doer needs and sixteen example profiles.
- [Wide waves](wide-waves.md) covers running the upper setting and merging what many doers hand back.
- [The complete loop](complete-loop.md) repeats a chain over a held Prefetch lane, with a free rehearsal.
- [Chains](chains.md) covers `run_chain.py`, a chain of one-shots across models with a script check between tiers and a decider at the top.
- [Workflows](workflows.md) covers `workflow.py` jobs, recipes and the witness check.
- [Synthesis](synthesis.md) covers the structured citation check.
- [Examples](../examples/README.md) has two small jobs to plan for free.
