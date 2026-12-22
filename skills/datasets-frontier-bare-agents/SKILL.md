---
name: datasets-frontier-bare-agents
description: "Use when someone wants independent readers, a separate worker, a model chain, or a patch drafted, reviewed, challenged or chosen from several attempts. Covers choosing what to run, tool limits, cost planning and checking results. Skip it for small lookups, mechanical edits or a passing mention of agents."
---

# Bare Agents

Pick the agent, limit its tools and measure the result.

Cost follows turns times context: every tool call re-reads the whole conversation. So scripts fetch, cheap no-tools agents read, and a strong model is spent only where judgement is needed.

## Choose

- Skip agents for one or two known reads. Script mechanical answers.
- Pick the model from [which model for which job](references/full-guide.md#which-model-for-which-job).
- Use `run_oneshot.py` to judge a complete [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) packet without tools.
- Use `run_tool_worker.py` for a doer that must edit or test, with its own folder and the fewest tools.
- Use `run_chain.py` for [one-shots across models](references/chains.md).
- Use `workflow.py` to propose a locally checked patch to known text files. See the [examples](examples/README.md).

## Pick a [workflow recipe](references/workflows.md)

- `quick` suits a precise change with a strong check.
- `review` adds a reader and independent review.
- `adversarial` also seeks an input that breaks the proposal.
- `contest` compares several writers. Add `"adversarial": true` to challenge their proposals.
- Set `stages` or `writers` to vary models, effort, budgets or instructions.

## Plan, then launch

Run examples from this skill folder. Replace `WORK` with the full path to a job folder outside it.

```sh
python -I -B "scripts/run_oneshot.py" --prompt-file "WORK/steps.md" --packet "WORK/packet.md" --model sonnet --budget-usd 0.70 --cap-usd 0.75 --plan
python -I -B "scripts/workflow.py" plan "WORK/JOB.json"
python -I -B "scripts/workflow.py" run "WORK/JOB.json" --execute --cap-usd APPROVED_USD
```

- Only `run_oneshot.py` takes `--plan`. `workflow.py` plans with its `plan` command and `run_chain.py` with `dry`. `run_tool_worker.py` has no free plan. Add launch flags from [commands](references/commands.md).
- A workflow job names Prefetch's `job_packet.py` in its `prefetch` key. Only `examples/prepare.py` searches for a sibling clone or matching install.
- For doers and chains, show the model, count, tools and cap first.
- Confirm approval covers the job, data, model and total spend. Existing approval stands within its limits. Naming a skill or recipe grants none.
- Ask only for missing facts that block the work.
- Allow a nominal 5 US cents per one-shot batch for its probe, not per agent. Doers probe separately.
- Keep secrets out. Keep permission checks and guard hooks on. Report blocked work.
- Use `--contract` for one JSON object per packet. Omit it for [grouped questions](references/commands.md#grouped-questions), which return an array for `questions.py check`.

## How much one agent can read

Keep it under about 800,000 tokens when the model has a million-token window. Use a smaller packet when the task or context limit allows less. Numbered source code runs at about 2.4 bytes a token in the original samples. Notes and logs run at about 1.7 bytes a token. Measure your input when close to the limit.

`run_oneshot.py` warns above 1.3 MB and refuses to send a packet above 2.4 MB.

An agent holding a big packet should answer in one turn with no tools: any tool call re-reads it all.

## Check the result

- Stop at a failed stage. Read its error before spending again.
- Take cost from receipts. If missing, write "unknown" and reserve the full cap.
- Match quotes to the live source, then test behaviour.
- Run [`scripts/synthesis_check.py`](references/synthesis.md) on structured claims. The claim's words are not read. Resolve conflicting values using the rule `re-read that line; the source wins`.
- Run only trusted checkers. A copy is not a sandbox, so isolate generated code from credentials, private data and external access.
- Workflows write proposals to a new folder. Get the user's approval before applying `selected.patch`.

See the [full guide](references/full-guide.md) for more detail.
