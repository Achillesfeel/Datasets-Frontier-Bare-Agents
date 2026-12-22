# Wide waves of slim agents

A wide wave suits agents that start small and spend most of their time on local tools. For anything else, follow [SKILL.md](../SKILL.md). See [commands.md](commands.md#control-a-wide-wave) for all flags.

Run commands from the Bare Agents skill folder, in a clone or an installed copy. Use `python3` on Linux. Replace `WORK` with the full path to a job folder outside the project and skill folders.

## Free steps

- Read the machine and its suggested widths. This calls no model.

```
python -I -B scripts/calibrate.py
```

- Check `battery_saver` and `on_mains` first. Saver mode makes timings misleading.
- Treat the widths as estimates scaled from one laptop. The script cannot see plan limits, so start at `low`.
- Write `WORK/task.md` and create the work folders under `WORK`.
- Put a project name on the first line of `project.key` in each folder. A folder without that file gets its own key, with no warning.

## Steps that need authority

- Get approval for every launch, including reruns. The launcher prints its plan, then starts a paid probe without asking.
- Agree on folders, tools, width and total cap. The total cap is `--budget-usd` times one more than the folder count, because the probe gets a worker's budget.
- Get approval before exceeding any agreed limit.
- Name only the tools the task needs. Workers use them without prompting, and `Bash` can reach outside the folder.
- Treat a copied work folder as a copy, not a sandbox.

## Check one folder first

This example caps spending at US$1, including the probe.

```
python -I -B scripts/run_tool_worker.py --prompt-file "WORK/task.md" --dirs "WORK/a" --model haiku --tools Read,Grep --budget-usd 0.50 --jobs 1 --timeout 600 --out "WORK/live.jsonl"
```

- Look for `load check passed`, `1/1 finished cleanly` and exit code 0.
- Confirm the `guards` line shows the hooks you expect. The launcher passes on existing PreToolUse hooks unchanged.
- Read `WORK/a/result.json`. A clean finish does not prove a correct answer.

## Launch a bounded wave

Save `WORK/control.json` as UTF-8. Its values override the launch flags.

```json
{"jobs": 2, "per_key": 1, "stagger": 5, "pause": false}
```

This example caps spending at US$2.

```
python -I -B scripts/run_tool_worker.py --prompt-file "WORK/task.md" --dirs "WORK/b" "WORK/c" "WORK/d" --model haiku --tools Read,Grep --budget-usd 0.50 --jobs 2 --key-file project.key --per-key 1 --control "WORK/control.json" --confirm-count 3 --timeout 600 --out "WORK/live.jsonl"
```

- Use one launch per wave, because each launch pays for a probe.
- Keep `jobs` at 16 or below.

## Resize

- Edit `control.json` while the wave runs. The launcher reads it about once a second.
- Look for a line such as `control: jobs 2 -> 3`.
- Lower `jobs` to narrow the wave. Running workers still finish.
- Fix any control warning promptly. Bad values change nothing, and each distinct warning prints once.
- Compare completions a minute, not CPU use. Narrow the wave if completions stall or fall.

## Stop

- Set `pause` to `true` to stop new starts. Running workers continue, and the launcher waits until you resume or interrupt it.
- Press Ctrl+C to stop the launcher and its worker trees. Files already changed stay changed.
- Avoid force-killing the launcher on Linux, because workers can survive.
- Rerun only folders without an `"ok": true` row in `live.jsonl`. The launcher does not skip finished folders.

## Failures

- **Exit 4** means an unreadable prompt file or `--per-key` without `--key-file`.
- **Exit 5** means a setup problem, such as a missing folder or wrong confirmation count.
- **Exit 10** means at least one worker failed. Read its `error` in `live.jsonl`.
- **Exit 11** means a usage limit. Wait before relaunching.
- **Exit 12** means the probe failed or loaded too many tokens. No worker started.
- A timeout stops the worker tree and leaves its cost unknown. Any older `result.json` remains.

## Merge

- Run only relevant tests in each worker, then the full suite after each merged batch.
- Apply overlapping fixes one at a time.
- Update shared derived lines once, during the merge.
