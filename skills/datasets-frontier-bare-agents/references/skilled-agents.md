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
|`--skill PATH`|Replaces the same-name skill in each job, discovers skills and switches off other listed skills. Repeatable.|
|`--skills on`|Uses each job's `.claude/skills/` and hides nothing. Built-in skills stay listed.|
|Neither|No skills or slash commands.|

Prefer `--skill`. With it, the worker may invoke a named skill without prompting. The user’s limits still apply.

## Isolate the job

- Copy the job into a fresh, isolated folder per worker, away from any repository you value. Include only the files the job needs. Keep each folder separate from other workers and skill sources.
- Check the job’s `CLAUDE.md` and `.claude` content before launch. Skilled workers can load project settings and instructions inside the job. The launcher requests exclusion of parent memory files and parent `.claude/rules` folders.
- Before discovery, `--skill` removes any existing `.claude/skills/<name>` in the worker folder and copies in the requested skill. It can also change `.claude/settings.json` before the first read, then disable other skills there. These changes can persist even if the launch fails. Use a new folder to avoid replacing existing work.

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

- `--help` and reading local files make no model calls. A valid launch has no dry run. It prints the plan and proceeds without waiting.
- Check that approval covers the model, data, folders, local changes, tools and total spend. The printed figure allows one `--budget-usd` per worker and one for the probe.
- With `--skill`, reserve another full budget per folder for discovery. Some folders share a read. Claude Code can start a model call before the launcher stops it. There is no discovery receipt, and the printed estimate and reported usage exclude it.
- Include any separately authorised child launches. The launcher has no combined spending cap. Pushing, posting, deleting or acting outside the copy needs specific permission.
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

For this one-folder trial with `--skill` and `--budget-usd 1`, allow **US$3**. The plan shows US$2 for one worker and one probe. The extra US$1 covers possible discovery spend. Run only within the approved allowance.

```bash
python -I -B scripts/run_tool_worker.py --prompt-file "<jobs>/task.md" --dirs "<jobs>/trial" --model sonnet --effort medium --tools Bash,Read,Edit,Glob,Grep --skill "<skills>/debugging" --budget-usd 1 --jobs 1 --out "<jobs>/trial.jsonl"
```

## Check actual use

1. Look for `skills kept` and `load check passed` in the launcher's own output (standard error). These prove setup, not use.
2. Confirm exit 0 and `"ok": true` in the output file, and check `refused` there even when `ok` is true. If it is set, the trial has not passed: narrow the task or ask the user before you launch more.
3. Check the worker’s `result.json` and tool calls for evidence of skill use.
4. If further evidence is needed and authorised, use `session_id` to check only the matching local transcript. Otherwise report any uncertainty about actual use.
5. Review the diff and rerun the tests yourself.

Start more jobs only after all five checks pass and approval covers the new total. Give each new folder after `--dirs`, separated by spaces. Above 10 folders, add `--confirm-count` with the exact number.

## Handle failures

|Exit|Likely cause|
|---|---|
|2|Bad arguments, missing `SKILL.md`, duplicate worker folders or overlap with a skill source|
|4|Unreadable prompt file, output file could not be opened, or `--per-key` without `--key-file`|
|5|Missing or nested jobs, linked settings or skill directories, wrong confirmation count, missing Claude Code CLI or failed discovery|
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
