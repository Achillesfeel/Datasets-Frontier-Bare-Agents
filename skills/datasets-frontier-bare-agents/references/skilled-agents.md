# Skilled agents

Give a bare doer a skill when the skill's method matters to the job. Otherwise use a plain doer.

- Run commands from the Bare Agents skill folder, in a clone or an installed copy.
- Use `python3` if `python` is not found.
- Replace `<jobs>` and `<skills>` with real folders outside this skill.
- See [commands](commands.md) for other flags.

## Choose skills

- Pick one core skill and start the prompt with its `/name`.
- Add a helper only when the job needs it. Use at most three skills in total: one core and up to two helpers. Each description is read on every turn. With `--skill`, doers have started at 7,592 to 10,109 tokens (about 9,900 with two skills and five tools), against 12,300 for `--skills on` with nothing trimmed.
- Read each `SKILL.md` first, including its approval rules.
- Give Haiku a skill only when the job needs it. On 48 repair runs each it passed 15 with a skill and 24 without. Part of the loss was answers it returned in the wrong form. Sonnet and Opus did no better with one.

|Option|What loads|
|---|---|
|`--skill PATH`|Copies that skill into each job and switches off every other listed skill. Repeatable.|
|`--skills on`|Uses each job's `.claude/skills/` and hides nothing. Built-in skills stay listed.|
|Neither|No skills or slash commands.|

Prefer `--skill`. It also tells the agent to start the named skills without asking first. Every other approval rule still holds.

## Isolate the job

- Copy the job into a fresh folder, away from any repository you value.
- Never nest job folders or overlap them with skill sources.
- Check the copy's `.claude/settings.json` and `CLAUDE.md`, because both can load.
- Expect parent memory files and parent `.claude/rules` folders to be left out.
- Use another fresh copy when you change skills. Old files and off switches persist.

A copied job is not a sandbox. Bash can reach other files and the network. Your `PreToolUse` guards still apply.

## Choose minimal tools

Pick the shortest row that does the job and pass it to `--tools`. The agent uses the named tools without asking first. The launcher adds `Skill` itself.

|Kind|Tools|
|---|---|
|Reader|`Read,Glob,Grep`|
|Reporter|`Read,Glob,Grep,Write`|
|Inspector|`Bash,Read,Glob,Grep`|
|Fixer|`Bash,Read,Edit,Glob,Grep`|
|Builder|`Bash,Read,Write,Edit,Glob,Grep`|

## Get approval

- **Free steps** are `--help`, reading skills, preparing files and checking results.
- **Paid steps** are every valid launch. A valid launch spends money. There is no dry run. The launcher prints its plan line and starts without waiting.
- Get explicit user approval for the model, job count, spending ceiling and data sent.
- Get separate approval to push, post, delete or touch anything outside the copy.
- Write approved actions into the task. Tell the agent to stop and report if it needs more.

## Try one job

Check the launcher for free.

```bash
python -I -B scripts/run_tool_worker.py --help
```

Save this as `<jobs>/task.md`. Leave `{NAME}` as it is: the launcher fills in each folder's name.

```text
/debugging {NAME} fails its tests. Find the cause, fix it and prove it. Stay in this folder. Stop and report if you need approval.
```

Copy the failing project into a new folder `<jobs>/trial`. Follow [Isolate the job](#isolate-the-job).

After approval, run one job. `--budget-usd 1` limits each run, not the total: this command can spend up to US$2, US$1 for the probe and US$1 for the worker. Finding the skills costs nothing, because that start is stopped before any model call.

```bash
python -I -B scripts/run_tool_worker.py --prompt-file "<jobs>/task.md" --dirs "<jobs>/trial" --model sonnet --effort medium --tools Bash,Read,Edit,Glob,Grep --skill "<skills>/debugging" --budget-usd 1 --jobs 1 --out "<jobs>/trial.jsonl"
```

## Check actual use

1. Look for `skills kept` and `load check passed` in the launcher's own output (standard error). These prove setup, not use.
2. Confirm exit 0 and `"ok": true` in the output file, and check `refused` there even when `ok` is true. If it is set, the trial has not passed: narrow the task or ask the user before you launch more.
3. Find `session_id` in the job's `result.json`, then open that transcript under `projects` in the Claude configuration folder.
4. Look for the core skill's instructions and a `Skill` call for each helper.
5. Review the diff and rerun the tests yourself.

Run more jobs only after all five pass. Name each folder after `--dirs`, with a space between them, and get approval for the new total. Above 10 folders, add `--confirm-count` with the exact number.

## Handle failures

|Exit|Likely cause|
|---|---|
|2|Bad arguments, missing `SKILL.md` or overlapping folders|
|4|Unreadable prompt file|
|5|Missing or nested job, a `.claude` that is a link, more than 10 folders without the exact `--confirm-count`, missing Claude Code CLI or unlisted skill|
|10|A worker failed, timed out or ended on a refusal|
|11|Usage limit reached|
|12|Probe failed or start-up load exceeded 15,000 tokens|

- For an unlisted skill, match its folder name to its listed name.
- For extra skills or excess load, switch to `--skill` and a fresh copy.
- Check `refused` even when `ok` is true, because the agent may have recovered.
- Never remove a guard to clear a refusal. Narrow the task or ask the user.

## Example profiles

These are starting points. Supply the skills yourself. Only the Debugger was confirmed live: sonnet, medium, two skills and five tools, 9,886 tokens at start, 7 turns, 0.08 dollars. It loaded both skills and proved the fix by putting the bug back. Confirm each of the others on a real job before relying on it.

|Agent|Core|Helper|Kind|Model|
|---|---|---|---|---|
|Debugger|`debugging`|`verification-before-completion`|Fixer|sonnet|
|Bug prover|`red-green-proof`|`debugging`|Builder|sonnet|
|Reviewer|`review-pr`|`differential-review`|Inspector|opus|
|Security auditor|`security-audit`|`differential-review`|Reader|opus|
|Refactorer|`refactor-ops`|`verification-before-completion`|Fixer|sonnet|
|Test doctor|`test-engineering`|`debugging`|Fixer|sonnet|
|Test-first builder|`test-driven-development`|`verification-before-completion`|Builder|sonnet|
|Shell fixer|`bash-ops`|`debugging`|Fixer|sonnet|
|Python setup|`modern-python`|`verification-before-completion`|Builder|sonnet|
|CI reader|`gha-log-reader`|`debugging`|Inspector|sonnet|
|Deep reader|`deepread`|`writing-clearly-and-concisely`|Reporter|sonnet|
|Source checker|`source-audit`|None|Reporter + `WebFetch`|sonnet|
|Editor|`writing-clearly-and-concisely`|None|Reporter + `Edit`|sonnet|
|Planner|`writing-plans`|`spec-driven-development`|Reporter|opus|
|Skill tester|`skill-creator`|`debugging`|Builder|sonnet|
|Grader|`self-eval`|None|Reader|opus|
