# Bare Agents operations

Start with the [short guide](../SKILL.md). Reserve spend against this job's remaining authority. A budget is a ceiling. Plan the smallest meaningful trial before widening it.

- One known file or a mechanical answer usually needs no worker.
- A one-shot receives one prompt plus one packet. It gets no tools. The CLI can report extra continuations. Inspect the receipt.
- A doer works in a fresh folder with the tools it needs and an optional task skill. It can inspect missing context or edit its own copy. The folder is not a sandbox. Keep a way back.
- A [workflow](workflows.md) requests independent proposals on a Prefetch snapshot and checks them before selection. A [chain](chains.md) passes files through four tiers of one-shots, with a script check between tiers. Neither applies a proposal by itself.
- Check the packet and account authority before any launch. Keep scopes separate and exclude secrets. Do not infer safe context size from bytes alone. Read command limits in [commands](commands.md).

## Checking a finding

Use exact quotations and fresh lines. A quote proves location only. Ask the live [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) bridge for one line or pass several requests in one batch.

```sh
python -I -B "<prefetch skill>/scripts/bridge.py" "<index>" confirm "<path>" LINE "exact words"
python -I -B scripts/bridge_batch.py --bridge "<prefetch skill>/scripts/bridge.py" "<index>" "<work>/asks.json"
```

- Run both from the Bare Agents skill folder. Neither searches for Prefetch.
- `<prefetch skill>` is the full path to `skills/datasets-frontier-prefetch` in a Prefetch clone or installed copy.
- `<index>` is a live index folder that Prefetch holds open. `<path>` is relative to the indexed folder.
- `<work>/asks.json` is a JSON list of read-only requests, such as the one below. The batch takes `confirm`, `lines`, `find`, `ask` and `copies`.

```json
[{"do": "confirm", "path": "src/a.py", "line": 12, "quote": "words copied from that line"}]
```

The batch prints one part per request. A malformed or refused request shows `REFUSED` and the rest continue. It exits 3 when the index is not live.

Use [synthesis checks](synthesis.md) for structured claims. Test any changed behaviour in an isolated copy. The checker must be independent of the proposal.

## How many at once

```bash
python -I -B scripts/calibrate.py                 # the reading and three settings, as JSON
python -I -B scripts/calibrate.py --volume middle # one number for --jobs (--kind no-tools for one-shots)
```

It gives three settings, **low**, **middle** and **upper**. Start a new plan at low, because the script cannot see the plan's usage limit. Otherwise take the setting from `calibrate.py`. Tell the user your pick and carry on. One launch runs at most 16 at once (`--jobs` 1 to 16), and `--volume` never prints more. Widen or narrow a running doer wave with `--control`.

## Rules for every wave

- **The load check.** Each launcher first starts one probe agent as the real ones start, and starts nothing (exit 12) if it loads more than 3,000 tokens (one-shots), 12,000 (doers) or 15,000 (doers with skills). The probe is a paid call, costed apart from the agents.
- **Fan out with these launchers, not the Agent tool**, whose subagents carry the full context. If blocked, report the actual cause and preserve the completed work.
- **Tools are granted by name**, so permission checks stay on. Never pass `--dangerously-skip-permissions`.
- **The user's guard hooks go with every doer.** The launcher prints how many.
- **Agents spend the user's plan**, on the login `CLAUDE_CONFIG_DIR` names. Say how many, which model and the cap before starting. After a usage limit (exit 11), rerun only the unfinished ones.
- **A lane for a large run.** The chat that conducts it may open a lane first with prefetch's `lane.py`, and close it after the second run has confirmed. The agents inside do not use it.

Fill in this launch card and show it with the plan.

`login · model · effort · kind and tools · own folder · writes only in · may start agents · stops when · cap`

## Run it

See [commands](commands.md) for every flag, output and exit code.

1. **Pack.** Use Prefetch once for the batch. Count first if the size or duplicate content matters. Reuse numbered packets when they already cover the question. Cut the work into units that make sense alone, with a packet per one-shot and a throwaway project copy per doer. Compute any lookup many agents need once, by script.
2. **Write the prompt.** A bare agent cannot ask. Say what the material is, the steps, what a change must keep, and exactly what to hand back.
   For a doer, also name the files it must not touch, and when it must stop and report `BLOCKED` instead of guessing. It stops when a file it needs is missing, the task clashes with what it must not touch, or it cannot check success. Ask for a report that gives status (done, partial or `BLOCKED`), files changed, each check it ran with its last line of output, each decision it took and why, and what is left. Then you check its claims instead of trusting them.
3. **Fire** with the launcher for the kind, the model, `--jobs` from calibration and a budget per agent.
4. **Check every answer by script** where one can judge. Apply it in a copy and run the test. Take a doer's `.claude` folder out of its copy before the project's own check.

For doers, add these prompt lines where they apply.

- Write the report as you go.
- Give every long command a time limit.
- On Windows use forward slashes.
- Run only the tests that cover your change.

A detached orchestrator is one doer with `--tools Bash,Read,Write --skill <prefetch skill folder>`. It builds packets, fires `run_oneshot.py` branches, sends a wider packet to any that answer "not in packet", and hands back a table. Name in its brief the one launcher it may call. Its branches spend outside the doer's own cap, so approve and cap them separately.

## When an agent does not come back

- A timed-out agent has unknown cost. Reserve its cap until the cost is known.
- Inspect the run's own receipts and failed stage before rerunning. Avoid browsing unrelated sessions.
- Several agents silent at once with no command open points at a usage or rate limit.

## References

- [Commands](commands.md) lists every flag, output and exit code, with examples.
- [Skilled agents](skilled-agents.md) covers giving a doer skills, the tools each doer needs and sixteen untested example profiles.
- [Wide waves](wide-waves.md) covers running the upper setting and merging what many doers hand back.
- [Chains](chains.md) covers `run_chain.py`, a chain of one-shots across models with a script check between tiers and a decider at the top.
- [Workflows](workflows.md) covers `workflow.py` jobs, recipes and the witness check.
- [Synthesis](synthesis.md) covers the structured citation check.
- [Examples](../examples/README.md) has two small jobs to plan for free.
