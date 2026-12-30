# Wide waves of slim agents

A wide wave suits agents that start small and spend most of their time on local tools. For anything else, follow [SKILL.md](../SKILL.md). See [commands.md](commands.md#control-a-wide-wave) for all flags.

Run commands from the Bare Agents skill folder, in a clone or an installed copy. Use `python3` on Linux and macOS. Replace `WORK` with the full path to a job folder outside the project and skill folders.

## Free steps

- Read the machine and its suggested widths. The timed check takes about 6 seconds and calls no model.

```
python -I -B scripts/calibrate.py
```

- In the output, read `battery_saver` and `on_mains` before the widths. If `battery_saver` is true or `on_mains` is false, ask the user to plug in and turn saver mode off, then run the check again and use the new widths. If the user cannot, keep `jobs` at `low` for the whole wave. A `null` value was not measured: go on. Saver mode makes timings misleading.
- Treat the widths as estimates scaled from one laptop. The script cannot see plan limits, so start at `low`.
- Write `WORK/task.md` and create a separate fresh, isolated folder per worker under `WORK`.
- Put a project name on the first line of `project.key` in each folder. This name is the folder's key, not a password or API key. The [wave launch](#launch-a-bounded-wave) limits how many workers run at once on one key. A folder without that file gets its own key, with no warning, so it is not counted with its project. Two agents on one project fought over its shared temp files.

## Steps that need authority

- Confirm approval covers the folders, data, model, tools, width and total spend, including any reruns. The launcher prints a plan and proceeds without waiting.
- For each launch allow `--budget-usd` per folder plus one more for the probe. With `--skill`, also reserve one per folder for [possible discovery calls](commands.md#add-skills). The printed figure excludes discovery. There is no total cap flag.
- Add the trial, each wave and any child launches. Stay within the approved total.
- Name only the tools the task needs. Workers use them without prompting, and `Bash` can reach outside the folder. A copied work folder does not stop this.

## Check one folder first

Allow US$1 for this example, including the probe.

```
python -I -B scripts/run_tool_worker.py --prompt-file "WORK/task.md" --dirs "WORK/a" --model haiku --tools Read,Grep --budget-usd 0.50 --jobs 1 --timeout 600 --out "WORK/check.jsonl"
```

- Look for `load check passed`, `1/1 finished cleanly` and exit code 0.
- Confirm the `guards` line shows the hooks you expect. A PreToolUse hook is a check that runs before each tool call. Workers still run your existing PreToolUse hooks, and the launcher does not change them.
- Read `WORK/a/result.json`. A clean finish does not prove a correct answer.

## Launch a bounded wave

Save `WORK/control.json` as UTF-8. Its values override the launch flags. `jobs` is how many run at once, `per_key` how many of one key, `stagger` the seconds between two starts, and `pause` holds new starts.

```json
{"jobs": 2, "per_key": 1, "stagger": 5, "pause": false}
```

Allow US$2 for this wave, or US$3 including the one-folder trial.

```
python -I -B scripts/run_tool_worker.py --prompt-file "WORK/task.md" --dirs "WORK/b" "WORK/c" "WORK/d" --model haiku --tools Read,Grep --budget-usd 0.50 --jobs 2 --key-file project.key --per-key 1 --control "WORK/control.json" --confirm-count 3 --timeout 600 --out "WORK/live.jsonl"
```

- Use one launch per wave, because each launch pays for a probe. Launching one agent at a time ran the load check 198 times, a median of 36 seconds before each agent started work.
- `--confirm-count` is the number of folders in `--dirs`, 3 here. It is required only above 10 folders, but it is checked whenever given, and a wrong number exits 5.
- Keep `jobs` at 16 or below.

## Resize

- Edit `control.json` while the wave runs. The launcher reads it about once a second.
- Look for a line such as `control: jobs 2 -> 3`.
- Lower `jobs` to narrow the wave. Running workers still finish.
- Fix a control warning as soon as it prints. A bad value is not applied, so the wave may still be running as before. Until you fix it, do not rely on any change from that edit, including `pause`. Each distinct warning prints only once.
- Compare completions a minute, not CPU use. Narrow the wave if completions stall or fall.

## Keep the wave fast

These come from one run of 198 small doers on one laptop, so treat them as starting points. Compare a setting side by side on this machine only when the user asks for it and approves the extra launches.

- **Normal priority on a CPU with fast and slow cores.** On the i7-13620H (6 fast cores, 4 efficiency cores), Windows put below-normal processes on the slow cores: a guard hook took 0.6 to 0.8 s at normal priority and 21 to 48 s at below-normal. Block time fell from 3-5 minutes to 1-2.5 at normal priority. Start the launcher at normal priority.
- **Hooks are paid on every tool call of every agent.** The PreToolUse guard hooks took 9 to 33% of agent time in that run, two PowerShell starts per call. Keep guard hooks fast.
- **Context packets suit the cheaper models.** A `PREFETCH.md` per agent (test commands, the code around the finding, the tests that use it) gave Sonnet about 20% less wall time and 26% less tool time, and Opus nothing (median 2.3 minutes without, 2.7 with). Haiku was not measured. Keep packets small: handing an agent a whole project as a pack cost 28 to 43% more and saved about 10% of the time, on Sonnet and on Fable.

## Stop

- Set `pause` to `true` to stop new starts. Running workers continue, and the launcher waits until you resume or interrupt it.
- Press Ctrl+C in the launcher's terminal to stop the launcher and its worker trees. With no terminal, set `pause` to `true`, let running workers finish or reach `--timeout`, and tell the user the launcher still needs an interrupt. Files already changed stay changed.
- Avoid force-killing the launcher on Linux, because workers can survive.
- Rerun only folders with verified unfinished work and approval to retry. Check the latest row across all of this wave's `--out` files. If there is no row in any of them, inspect the changes and receipts first. A missing record alone cannot establish that a worker did nothing. Use fresh folders for approved retries. The launcher appends and does not skip finished work, so give each launch its own file, such as `WORK/live-2.jsonl`, and keep the earlier files.

## Failures

- **Exit 4** means an unreadable prompt, `--per-key` without `--key-file`, or an `--out` file the launcher could not open. In the last case it stopped before discovery or a worker launch.
- **Exit 5** means a setup problem, such as a missing folder or wrong confirmation count.
- **Exit 10** means at least one worker failed. Read its `error` in that launch's `--out` file.
- **Exit 11** means a usage limit. Stop and tell the user, with any reset time in the worker's `error` in that launch's `--out` file. If the launcher printed `no worker started`, the probe met the limit and there is no row: take the reset time from that line. Relaunch only after that time has passed and the user approves the launch. With no reset time, ask the user when to try again.
- **Exit 12** means the probe failed or loaded too many tokens. No worker started.
- A timeout stops the worker tree and leaves its cost unknown. Its `result.json` is rewritten with `"timed_out": true` and the partial output, so no older file remains.

## Merge

- Run only relevant tests in each worker, then the full suite after each merged batch. Running the whole suite 3 to 4 times per agent took up to 66% of all agent time. With each agent running only the tests that cover its change, and one merge script running the whole suite after each batch and setting aside any patch that breaks it, block time fell from 13-37 minutes to 3-5.
- Apply overlapping fixes one at a time.
- Apply patches file by file, and byte for byte. A patch treated as all-or-nothing lost 18 of 36 fixes to one README line. Git Bash's `patch` also refuses every hunk of a file with Windows line endings unless it is given `--binary`: that set aside five good fixes twice.
- Leave lines that every worker would change, such as a count, an index or a version number, to one edit after the merge.
