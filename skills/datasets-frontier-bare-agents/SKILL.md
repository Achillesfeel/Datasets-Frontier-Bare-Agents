---
name: datasets-frontier-bare-agents
description: 'Scripts that launch separate model runs, paid from a budget. Use when the user gives a budget for agents or says you may use them, asks for a swarm, a hyperscale run, one-shots or a number of Haiku, Sonnet, Opus or Fable agents, readers, reviewers or builders, or wants a second opinion from another model, a delegated worker that edits and tests, a model chain, or a patch drafted, reviewed, challenged or chosen from several attempts by separate runs. Skip it for small lookups, mechanical edits, an ordinary code change you can make and test yourself, or a passing mention of agents.'
---

# Bare Agents

Pick the agent, limit its tools and measure the result.

Cost follows turns times context: every tool call re-reads the whole conversation. So scripts fetch, cheap no-tools agents read, and a strong model is spent only where judgement is needed. Keep inputs small and gather evidence once.

## Find the scripts

In Claude Code, invoke the installed plugin with `/datasets-frontier-bare-agents:datasets-frontier-bare-agents`. The skill directory is `${CLAUDE_SKILL_DIR}`. Resolve script and guide paths from that directory, even when the current project is elsewhere.

For a copied skill or an unexpanded placeholder, use the full path of the folder containing this `SKILL.md`, `scripts/` and `references/`. In a checkout that folder is `skills/datasets-frontier-bare-agents`. Use the copied skill's own name when invoking it directly. Keep job files in a separate folder.

## Match the shape to the job

Choose the smallest route that fits. A reader can start from an existing reviewed file. For a checked patch, the workflow calls Prefetch’s `job_packet.py`. If the worker needs evidence beyond the listed files, use `packet.py --for slice` or `--for job` and put the result in the optional `context` field.

| The job | Shape |
|---|---|
| One or two reads, or an answer a script can give | No agent |
| A targeted change to known files | A **pair**, `build-review`: one builds, another who has not seen the builder's reasons judges it |
| A targeted piece of writing or change that needs the material understood first | A **pair**, `read-write`: one reads and says what is needed, one writes it |
| A change that a check you trust can decide | `quick`, or `gated` to start cheap and climb |
| A costly mistake, or several good answers | `adversarial` or `contest` |
| Many separate units, or reports that name no file | One-shots on packets, or [an orchestrator](#hand-over-a-whole-fan-out) that fetches and fires them |

A pair has up to two worker stages, each with a separate start-up probe. It can stop early and does no automatic repair. Check the plan for the full allowance.

After each result, ask what a careful engineer would do now. Failed: find out why before anyone writes another patch. Passed first time: try to break it. Nothing breaks it: check the history and the docs the packet listed, then write it up. Stop when the user has what they asked for.

## Choose

- Skip agents for one or two known reads. Script mechanical answers.
- State the request precisely before you pay for a stronger model. On the same 12 jobs, precise requests passed 83% and vague ones 43%.
- Pick the model from [which model for which job](references/full-guide.md#which-model-for-which-job).
- Use `run_oneshot.py` to read a complete packet without tools. Supply your own text or use a [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) packet.
- Use `run_tool_worker.py` for a doer that must edit or test, with its own folder and the fewest tools. To give the doer a skill, read [skilled agents](references/skilled-agents.md) first.
- Use `run_chain.py` for [one-shots across models](references/chains.md). To repeat it over a held Prefetch lane and read only the last tier's result, follow [the complete loop](references/complete-loop.md).
- Use `workflow.py` to propose a locally checked patch to known text files, by a pair or a longer recipe. See the [examples](examples/README.md).

For an uncertain or costly change, consider the [measured route](references/workflows.md#start-from-a-brief). The `brief` and `check` commands plan for free by default. Adding `--execute --cap-usd APPROVED_USD` to either starts a paid draft with its own probe. Budget each draft and the final run separately within the approved total.

1. State the whole job. `workflow.py brief` drafts a list of what to state. The user must read and correct it, then save it as the job's `brief_file`. A precise request can skip the draft.
2. Use `workflow.py check` if you need a draft check. Read it before running it. In isolation, verify it catches the fault and accepts the intended behaviour: a wrong check certifies a wrong patch, and the measured runs ran their checks unread. Set `check_model`: left unset it falls back to the job's `model`. Use Opus as `check_model` when a wrong patch is costly. In the study scripts Sonnet cost about half as much per check as Opus. Do not use Haiku to draft the check: with precise requests and Haiku drafting it, the ladder got 27 of 48 runs right and stopped 20 times.
3. Recipe `gated` with a model `ladder` then runs behind that check. The measured runs set `stop_if_baseline_passes` and `share_check_output` to `true`. Both default to `false`. The second sends check log text to a model.

On 24 jobs with a simulated user, the shipped commands gave 23 correct and none wrong with Opus drafting the check, and 19 correct and 3 wrong with Sonnet. In the separate study scripts, Opus alone got 22 of 48 vague requests right. With precise requests, Sonnet alone fixed all 36 runs needing a repair (18 jobs run twice). The ladder helped on the six runs where nothing should change.

Unread drafts gave 14 of 48 correct and 30 wrong patches. One typed line gave 25 correct and a paragraph 32. By default `workflow.py` rejects a brief with unresolved question marks at line ends. It cannot tell whether anyone read it.

## Pick a [workflow recipe](references/workflows.md)

- `quick` suits a precise change with a strong check.
- `build-review` and `read-write` are the two pairs, for a small, targeted job.
- `review` adds a reader and independent review.
- `adversarial` also seeks an input that breaks the proposal.
- `contest` compares several writers. Add `"adversarial": true` to challenge their proposals.
- `gated` runs a model `ladder` behind a check you have read.
- Set `stages` or `writers` to vary models, effort, budgets or instructions.

## Plan, then launch

Use the full script paths below after Claude Code expands the skill directory. For a copied skill or manual shell command, substitute the actual [skill folder](#find-the-scripts) first. Replace `WORK` with the full path to your job folder. Make it a private folder outside the project, the skill folder and any Git checkout: packets, answers and receipts hold source text and must not be committed. Use `python3` if `python` is not found.

Set up the files first:

- `steps.md` is the prompt you write for the agent.
- `packet.md` is the reviewed input for a one-shot. Use its real path. This route works without installing Prefetch.
- For many packets, give `--packets-dir` a folder that holds only the packets to send, such as `WORK/packets`. Every `*.md` in that folder is one paid agent, except an earlier run's answers. Keep `steps.md`, the brief and any wider packet (`NAME.wide.md`) out of it: one unit beside those three planned as four agents. The plan lists `packet_names` and `warnings`. Read both, and check the count equals the number of units, before you launch.
- `JOB.json` is the workflow job file you write. Read [workflows](references/workflows.md) for its keys and for the `brief` and `check` commands.

Plan for free:

```sh
python -I -B "${CLAUDE_SKILL_DIR}/scripts/run_oneshot.py" --prompt-file "WORK/steps.md" --packet "WORK/packet.md" --model sonnet --budget-usd 0.70 --cap-usd 0.75 --plan
python -I -B "${CLAUDE_SKILL_DIR}/scripts/workflow.py" plan "WORK/JOB.json"
```

The next command spends money. Replace `APPROVED_USD` with the total the user approved. Never choose it yourself.

```sh
python -I -B "${CLAUDE_SKILL_DIR}/scripts/workflow.py" run "WORK/JOB.json" --execute --cap-usd APPROVED_USD
```

- Only `run_oneshot.py` takes `--plan`. Remove it to launch. `workflow.py` plans with its `plan` command and `run_chain.py` with `dry`. `run_tool_worker.py` has no free plan, so its first run is paid.
- Each launcher takes different flags. Get them from [commands](references/commands.md) before you launch.
- A workflow can include an extra `context` file. Check it for private data first: every model stage sends it to a model.
- Put the full path to Prefetch's `job_packet.py` in a workflow job's `prefetch` key. `workflow.py` does not search for it. Only `examples/prepare.py` does.
- Show the model, count, tools and spending allowance. Check the chain's `dry` estimate against its approved cap. Tool workers have no total cap flag. Reserve one `--budget-usd` per worker and one for the probe. With `--skill`, also reserve one per folder for possible [discovery calls](references/skilled-agents.md#get-approval) outside the printed estimate. Use fresh, isolated folders because skill copies and project settings can be replaced.
- Confirm approval covers the job, data, model and total spend. Existing approval stands within its limits. Naming a skill or recipe grants none.
- Ask only for missing facts that block the work.
- Allow a nominal 5 US cents per one-shot batch for its probe, not per agent. Doers probe separately.
- Keep secrets out. Keep permission checks and guard hooks on. Report blocked work.
- Use `--contract` for one JSON object per packet. Omit it for [grouped questions](references/commands.md#grouped-questions), which return an array for `questions.py check`.

## Hand over a whole fan-out

One doer that holds only the Prefetch skill can run many readers for you. It does not read the project itself:

1. It builds one packet per unit with one Prefetch command.
2. It fires one no-tools reader per packet with `run_oneshot.py --contract`.
3. For each reader that answers `needs_context`, it builds one wider packet with `--missing-from` and asks a fresh reader once.
4. It hands back a table.

Measured once: 11 of 12 reports placed, none wrong, in five turns and about two minutes. Get approval for its total first, because its readers spend outside its own budget. [How to launch it](references/full-guide.md#run-it)

## How much one agent can read

Keep it under about 800,000 tokens when the model has a million-token window. Use a smaller packet when the task or context limit allows less. Numbered source code runs at about 2.4 bytes a token in the original samples. Notes and logs run at about 1.7 bytes a token. Measure your input when close to the limit.

`run_oneshot.py` warns above 1.3 MB and refuses to send a packet above 2.4 MB. These limits count bytes, not tokens. A packet the script accepts can still be too big: notes and logs reach 800,000 tokens at about 1.36 MB, and numbered code at about 1.9 MB. For notes and logs, treat the warning as the limit.

An agent holding a big packet should answer in one turn with no tools: any tool call re-reads it all.

## Check the result

- Stop at a failed stage. Read its error before spending again.
- A row with `model_swap` was answered by another model than the one you asked for, after a safeguards stop. It is never `ok`. Read the kept answer, then accept it by hand or run that job again on a model you name.
- Take cost from receipts. If missing, write "unknown" and reserve the full cap.
- Match quotes to the live source, then test behaviour.
- Run [`scripts/synthesis_check.py`](references/synthesis.md) on structured claims. The script does not read the claim's words, so a pass does not prove the wording. When two values conflict, re-read the source line. The source wins.
- Run only trusted checkers. A copy is not a sandbox, so isolate generated code from credentials, private data and external access.
- Workflows write proposals to a new folder. For `selected.patch`: apply it without asking when the user asked for the change to be made, the check passes and it can be undone, as in a clean Git tree. Otherwise ask first, and always ask when it deletes a file or touches client or private data. Then say what changed.

See the [full guide](references/full-guide.md) for more detail.
