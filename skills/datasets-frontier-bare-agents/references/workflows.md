# Produce a checked patch with Prefetch

Use `scripts/workflow.py` when the user wants a change to a known set of text
files and a local check can judge the result. For a lookup, read the files.
For mechanical changes, use a script. For an end-to-end starting point, see
[the notice and paging examples](../examples/README.md).

## Choose a recipe

| Recipe | Best fit | What happens |
|---|---|---|
| `quick` | A precise change with a strong check | One writer proposes edits. A failed check stops the run. |
| `review` | A change that also needs judgement | A reader briefs the writer and the reviewer. Proposals that pass the check get independent review. |
| `adversarial` | A plausible fix can break on a boundary case | After review, an independent challenger tries to refute the proposal with a concrete input. The runner checks the evidence and resolves objections. |
| `contest` | Several approaches could work | A shared reading goes to 2–10 independent writers. The check runs on each proposal. Passing ones get independent reviews. A blind judge chooses among distinct eligible options. |
| `gated` | A trustworthy check decides the result | The check runs free on the originals first. One writer per rung of a model ladder. The first passing proposal wins, with no review. See [Climb a model ladder](#climb-a-model-ladder). |

All recipes finish locally. The runner repeats the check on a fresh copy before
emitting a patch. A passing unchanged proposal produces a summary without a patch.
A review, adversarial or contest job can try **one repair in total**, only when no
proposal qualifies. It uses a concrete rejection or a failed check, starts again
from the original files and repeats the checks. Missing evidence alone does not
trigger a paid repair. Reviewers see the reader's brief but never a writer's
explanation. The contest
judge sees unnamed patches and can choose only an existing option. With a sole
option, or identical eligible patches, there is no judge call. The `gated`
recipe repairs differently, as described below.

**When the reader says no change is needed** in a `review` or `adversarial` job, the
check runs once on the untouched files, in `builds/reader/`, at no model cost.

- If it passes, no writer is called. The reader's verdict goes to the usual review,
  and challenge if any, as candidate `reader`. Approval ends the run with verdict
  `unchanged`. A rejection uses the one repair. A check alone cannot show that the
  request is met, so the reader's word is never final.
- If it fails or times out, the verdict is overruled. The writer runs, and the
  brief says what the check found.
- If it cannot start (the script is missing, say), the run ends with exit 4 before any writer is paid.

`SUMMARY.md` states which of the three happened. `ceiling_usd` in the plan already
covers all three, so the approved cap does not change. In a `contest` job the
writers run whatever the reader says.

## Set up the job

Place `JOB.json` beside the source directory. `workflow.py` does not search
for [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch), so
the job must name it in `prefetch`. The path below assumes the job directory
sits beside a `Datasets-Frontier-Prefetch` clone. Use a trusted local copy of
Prefetch's `scripts/job_packet.py`. This example checks plain text without
executing generated code. Start with `src/label.txt` containing `Closed` and a newline.

```json
{
  "root": "src",
  "files": ["label.txt"],
  "editable": ["label.txt"],
  "output": "result-01",
  "request": "Replace Closed with Open and retain the final newline.",
  "prefetch": "../Datasets-Frontier-Prefetch/skills/datasets-frontier-prefetch/scripts/job_packet.py",
  "check": ["python", "-I", "-B", "-c", "from pathlib import Path; raise SystemExit(Path('label.txt').read_text() != 'Open\\n')"],
  "recipe": "quick",
  "model": "haiku",
  "effort": "low",
  "budget_usd": 0.30,
  "jobs": 1
}
```

- `root`, `output` and `prefetch` are relative to the job file, or absolute.
  Use forward slashes in `files` and
  `editable`, both relative to `root`. Each entry must already exist. A writer can
  only replace lines that already exist in an `editable` file. For a new file, first
  create it with one line of placeholder text, then list it.
- `editable` defaults to `files`. List trusted reference files and tests in
  `files` only, with an explicit `editable` subset for changes.
- Choose a fresh `output` outside `root`. Another attempt needs another directory.
  Keep the prior attempt and compare its summary. After a stop, [reuse its finished
  stages](#resume-after-a-stop). Discarding a proposal needs
  no reverse patch.
- `check` is a trusted argument list, run without a shell in each candidate's
  copy of the listed files. Use a program on PATH or a path relative to the job.
  Write `python3` if `python` is not on PATH.
  **Other arguments are passed literally**. Relative paths inside those arguments
  resolve in the candidate copy. Use an absolute path for external checker scripts.
  Exit zero means pass. `check_timeout` defaults to 60 seconds per local check.
- A failed check sends its exit code to the repair worker. Set
  `share_check_output` to `true` only if the last 2,000 log bytes are safe to send.
  It defaults to `false` in every recipe.
- `jobs` is 1–16. A batch groups workers with the same model, effort and budget.
  Each batch starts one load probe. The default effort is `low`.

**Trust boundary.** The user must trust the job, checker, executable paths and
Prefetch script. A copy protects the patch target. It does not sandbox a process.
A checker that imports a proposed module executes model-written code. Use a static
checker or run in a restricted disposable environment with no private data,
credentials or external access available to the checked code. Keep checker scripts
outside editable paths. Treat all output, including summaries and logs, as
untrusted local material. Never include credentials, private files or instructions
to publish, apply or deploy in a job.

## Start from a brief

Use this for a change that matters, and always when the request is vague. It was measured on 24 fresh held-out repair
jobs, each run twice. **The user was simulated**: a model holding the precise
intent stood in for a person.

| What the workers got | Correct |
|---|---|
| Raw vague request, one-shot | Haiku 22 of 48, Sonnet 29 of 48, Opus 22 of 48 |
| Brief corrected by the user, one-shot | Haiku 40 of 48, Sonnet 42 of 48 |
| Corrected brief, check drafted from it by Opus, `gated` ladder | 47 of 48 |
| The same with Sonnet drafting the check | 45 of 48 |
| Full precise request and no draft, Sonnet check, `gated` ladder | 46 of 48 |
| The same with Opus drafting the check | 45 of 48 |
| The same with Haiku drafting the check | 27 of 48, with 20 stopped |
| Full precise request, one-shot | Haiku 40 of 48, Sonnet 44 of 48, Opus 46 of 48 |
| Draft brief used unread, one-shot | Haiku 11 of 48, Sonnet 13 of 48 |
| Draft brief used unread, same `gated` route | 14 of 48, with 30 wrong patches |
| Draft plus one line typed by the user (20 words), same route | 25 of 48, with 18 wrong patches |
| Draft plus a paragraph from the user (60 words), same route | 32 of 48, with 13 wrong patches |

- The `gated` runs with a corrected brief delivered no wrong patch. One stopped
  without an answer. They cost about US$0.12 a job, and 32 of the 35 patches came
  from the Haiku rung.
- Those runs used the ladder Haiku, Sonnet, Opus with `check_model` set to Opus.
  They set `stop_if_baseline_passes` and `share_check_output` to `true`. Both
  default to `false`, and the second sends check log text to a model.
- Study scripts drove the recipe for the table above. Through the `brief`, `check`
  and `run` commands, on all 24 jobs with a simulated user: with Opus drafting the
  check, 23 correct, none wrong and 1 stopped; with Sonnet, 19 correct, 3 wrong,
  1 stopped and 1 refused for a guess mark. Each wrong run had a check that the
  reference answer fails.
- Nobody read the drafted checks in any measured run. Reading the check is the
  step that would catch a wrong one.
- **An unread brief is worse than no brief.** With nothing corrected, the `gated`
  route delivered 30 wrong patches in 48 runs. Each passed its check, because the
  check was drafted from the same wrong brief. A check only proves that a patch
  matches the brief.
- **The user's words are what count.** A full correction inserted or changed about 114 words in
  the draft. Ticking lines, answering lettered questions, giving one example or
  having a stronger model draft the brief showed no clear gain over the unread
  draft in one block of 24 runs each (6 to 9 of 24 correct).
- **Who drafts the check.** In the study scripts Sonnet gave 91 of 96 correct
  against 92 for Opus, with no wrong patch from either, at about half the cost a
  check. Through the commands Sonnet's runs delivered 3 wrong answers in 24 and
  Opus's none. Use Opus when a wrong patch is costly. Haiku could not draft a
  usable check for about half the jobs.
- **A precise request needs no draft, and often no route.** A Sonnet or Opus
  one-shot fixed 36 of 36 jobs that needed a fix. The check and the ladder fixed
  34 of 36 and stopped twice. Their gain was on jobs where nothing should change:
  6 of 6 left alone, against 2 and 4 of 6. That rests on 3 such jobs run twice.
  The last 3 of the 24 jobs could not be done as asked, so the right answer was to stop.
- **Where a check already exists** the ladder alone cost about US$0.01 a job.
  Drafting the check was the dear part (US$0.04 with Sonnet, US$0.09 with Opus).

1. `workflow.py brief JOB.json` plans one call for free. After approval, add
   `--execute --cap-usd APPROVED_USD`. Optional `brief_model` replaces `model`.
   The job needs no `check` yet.
2. Read and correct `BRIEF.draft.md` in `output` with the user. Settle every line ending in
   a question mark. Nothing continues from a draft.
3. Save the confirmed text, at most 4,000 bytes, and set `brief_file` to its path
   relative to the job. Choose a fresh `output`. `plan` and `run` require a `check`.
   If the job has none, [draft one first](#draft-the-check-from-the-brief). Then plan and run. Every prompt
   that shows the request then shows the brief after it.

**A brief with guess marks is refused.** `workflow.py check`, `plan` and `run` exit 2
before any model call if a line of `brief_file` ends with a question mark. Trailing
spaces, `*`, `_` and backticks are ignored, and a question mark inside a line does
not count. Correct or confirm each line and remove its question mark.

A check only proves that a patch matches the brief, and all 30 wrong patches above
passed theirs. All 48 unread Sonnet drafts and all 24 Opus drafts measured still held a guess mark, against 1 of 48
briefs that a simulated user had corrected.

The guard only sees the marks. In 144 briefs that a chat had rewritten from a
partial reply (ticks, lettered answers, one line, a paragraph) none were left, and
61 of those runs delivered a wrong answer. No marks does not mean confirmed.

To go on anyway, set the job key `allow_unconfirmed_brief` to `true`. It must be a
JSON boolean and defaults to `false`. The plan output and `result.json` then carry
`unconfirmed_brief_lines`, the number of lines still marked.

## Draft the check from the brief

The command asks the model for one of two forms.

- **One function.** When every entry in `files` is a `.py` file, the model writes only
  `check(m)`, where `m` maps each file name without `.py` to its loaded module.
  `workflow.py` writes the loader above it and the call below it.
- **Whole script.** For any other job, and when two files share a module name, the model
  writes the complete script, loader included.

In 48 confirmed briefs, with a simulated user and scored against hidden reference
answers, the function form gave 44 valid checks with Sonnet and 42 with Opus, against
35 and 38 for the whole script. It would have certified a wrong result in 4 (Sonnet)
and 6 (Opus) of the 48, against 12 and 9 for the whole script.

The optional job key `check_form` forces `"function"` or `"script"`. `"function"` is
refused with exit 2 if a file is not a `.py` file or two share a module name.

Either way `CHECK.draft.py` is one complete script. Run it from the folder that holds
the job's files. In the function form it exits 0 only when `check(m)` returns. A failed
assert, any other error or a module that cannot load prints one line and exits 1.

1. With `brief_file` set, `workflow.py check JOB.json` plans one call for free.
   After approval, add `--execute --cap-usd APPROVED_USD`. Optional `check_model`
   replaces `model`. The job needs no `check` yet. `plan` and `run` require one.
2. Read `CHECK.draft.py` in `output` and compare each assert with the brief before
   pointing `check` at it. **It is model-written code**, and a build copy is not a
   sandbox. The command never runs it. `"compiles": true` means only that the file
   parses. `"compiles": false` means the file does not parse or, in the function
   form, that the reply is not just that function. That second case comes with a warning.
3. Set `check` to `["python", "-I", "-B", "/absolute/path/CHECK.draft.py"]`, choose
   a fresh `output`, then plan and run. Nothing continues from a draft.

Exit 6 with verdict `undecided` means a decision is missing and no script was
written. Settle it with the user, add it to the brief and draft again.

## Plan first

Run these commands from the Bare Agents scripts directory,
`skills/datasets-frontier-bare-agents/scripts`, and substitute the
job path. Planning validates the configuration and paths. It runs no checker,
packet builder or model, and writes no files. Write `python3` if `python` is not
on PATH, here and in every command below.

```sh
python -I -B workflow.py plan JOB.json
```

Check the inputs, account, models, instructions and total with the user.
`ceiling_usd` includes every possible worker budget and a US$0.05 probe per
launcher batch. This conservative sum includes conditional branches even when
they cannot run together. After any edit to the job, run `plan` again and use the new total.
The quick example plans one worker and one probe for US$0.35.

Only after explicit approval for the data, model and spend, replace
`APPROVED_USD` with the authorised amount.

```sh
python -I -B workflow.py run JOB.json --execute --cap-usd APPROVED_USD
```

A run refuses a cap below the plan. The launcher passes a budget to each
model and the runner checks receipts before another batch. The cap is a
launch decision. Actual billing depends on the provider. Missing costs
reserve the corresponding budget. Missing, malformed or unexpected receipts stop the run. Inspect all charges. A repeated identical receipt is counted once with the potential duplicate reserved. A valid receipt with no price reserves its limit.

## Resume after a stop

A usage limit, a killed process or a failed launch leaves finished, paid stages in
`output`. Choose a fresh `output` in the job, then name the earlier folder, relative
to the current directory or absolute.

```sh
python -I -B workflow.py plan JOB.json --reuse PRIOR_OUTPUT
python -I -B workflow.py run JOB.json --reuse PRIOR_OUTPUT --execute --cap-usd APPROVED_USD
```

- **A stage is reused only if its inputs are identical**: file bytes, request, brief,
  recipe, model, effort, prompt text and the evidence from earlier stages. A
  changed stage is paid again, and so is any later stage that receives different
  evidence. `budget_usd`, `jobs` and `check` can change, and so can a ladder's
  length: add a rung and only that rung is paid.
- Reuse works per launcher batch. Every worker in it needs an `ok` receipt and a
  usable reply. A half-finished batch is paid again in full. Outside `gated`, so is
  one with a malformed reply, invalid edits or invalid evidence.
- **A valid verdict is kept even if it ended the earlier run**, such as
  `insufficient`. To ask again, change its input or omit the flag.
- Local checks always run again. With `share_check_output`, a log that holds a
  time or an output path changes the repair prompt, so that repair is paid again.
- The plan adds `reuse`: the reused `stages`, `pays_from` (the first started stage
  to pay again, and why), `full_ceiling_usd` and `ceiling_if_checks_repeat_usd`.
  `ceiling_usd`, `agents` and `probes` leave out only stages that no local check can
  affect. Those marked `depends_on_checks` are still reused when their inputs
  match, but the cap must cover them.
- **After a reader's `unchanged`, the free check runs again and decides what is left.**
  A check that passes again keeps the reader's review and calls no writer. A check that
  overrules the reader with the same outcome keeps the writer. The plan leaves that
  writer out of `ceiling_usd`: it is reused, or not needed because the check now
  passes, or the run stops because the check now fails in another way.
- If a stage left out of the ceiling cannot be reused after all, the run stops
  with exit 4 before paying for it. Resume from that new output to keep what it did reuse.
- In `result.json`, reused stages carry `"reused": true` and are absent from
  `calls`. `reported_usd`, `unknown`, `reserved_usd` and the token totals cover new
  calls only. `reuse` records each original cost. Do not add it to
  the earlier run's total. Each reused `<stage>/<batch>/` holds the copied
  `answers/` and a `reused.json` marker.
- The earlier folder is only read. A resumed run can itself be resumed.
- An alias such as `haiku` counts as the same model even if the provider has moved
  it since. Omit the flag after an update to Bare Agents or after a long gap.

## Vary the writers and reviewers

For `contest`, add these optional job keys. Per-stage settings replace defaults.
Writer settings override the write stage. Instructions supplement the role and
never change the reply format. Omit `writers` for two different default prompts.

```json
{
  "writers": [
    {"instruction": "Prioritise the smallest change."},
    {"model": "sonnet", "budget_usd": 0.60, "instruction": "Work from the edge cases."}
  ],
  "stages": {
    "review": {"effort": "medium", "instruction": "Check backwards compatibility."},
    "contest": {"model": "sonnet", "budget_usd": 0.60}
  }
}
```

Use only active roles among `read`, `write`, `review`, `challenge`, `adjudicate`,
`repair` and `contest`. When a `review` job's request is already precise,
`"stages": {"read": false}` drops the reader and its probe. A repeated review or challenge inherits its original
settings. Model names and efforts follow [the launcher](commands.md).

## Climb a model ladder

Choose `recipe: gated` and list 1–10 models in `ladder`, cheapest first, such as
`["haiku", "sonnet", "opus"]`. An entry can instead be an object with `model`,
`effort`, `budget_usd` or `instruction`, which overrides the defaults for that rung.
`stages.write` sets rung 1 and `stages.repair` sets later rungs.

1. Before any paid call, the check runs once on the untouched files in
   `builds/baseline/`. Its exit is recorded. With `"stop_if_baseline_passes": true`,
   a pass ends the run with exit 0, verdict `already_passes` and no spend.
   A check that cannot start on the untouched files (the script is missing or the
   command is not found) ends the run with exit 4 and no spend.
2. Rung 1 writes a proposal and the check runs on it. A pass selects it. There is
   no reviewer.
3. On a failure, the next rung gets the request, the original files, the failed
   proposal and the check exit. It writes a complete repair against the originals.
   With `"share_check_output": true` the repair also gets the last 2,000 log bytes.
   See [Set up the job](#set-up-the-job) before you set it.
4. A malformed reply, invalid edits, `insufficient`, a failed check or a check
   timeout fails the rung. After the last rung, the run stops with exit 6.
   A launch, receipt or budget fault stops the run instead of climbing.

The plan lists each rung's ceiling, and `ceiling_usd` counts every rung and probe.
`result.json` adds `baseline_exit`, `passed_rung` and `ladder`, with each rung's
outcome, failure, reported cost and reserve. `SUMMARY.md` shows the same table.
If the check already passed on the originals, the summary says so beside any result.

Do not use `gated` without a trustworthy check. A pass is the only gate, so a weak
check accepts wrong work unreviewed. Choose `review` or `adversarial` instead.

## Challenge a proposal

Choose `recipe: adversarial` or add `"adversarial": true` to a contest job.
A challenger sees the request, original files and proposed files without the
writer's explanation or reviewer verdict. It supplies `status`, `input`,
`expected`, `observed`, `file`, `line`, `quote` and `reason`. The three values for
the case can be native JSON. `observed` is the challenger's prediction.
A citation must occur on that line in the proposed copy. A `clear` result
requires matching expected and observed values. A `challenge` requires a
mismatch. Malformed or insufficient evidence blocks the run.

Without a local witness, a separate adjudicator traces each objection on the
same input. It must supply a cited `sustain` or `rebut` with consistent results.
The script checks the citation, input and verdict. Logical correctness still
depends on the judgement of the models.

When you have an independent oracle, provide `witness_check` as a trusted
argument list. Write the command as for `check`: no shell, same path rules.
**The exit codes are the reverse of `check`.** Exit 0 means the witness reproduced
a mismatch. Exit 1 means it verified a match, and only when the last line it prints is
`WITNESS: MATCH`. This replaces the paid
adjudicator and checks **every** challenge, even a clear prediction. It receives
the challenger object on standard input as UTF-8 JSON, in another fresh copy.
Derive the right answer independently from the input. Validate the input and
handle all errors explicitly. An uncaught Python error exits 1 too, so without that
line the run stops instead of clearing the candidate.

| Witness exit | Meaning | Action |
|---|---|---|
| 0 | Reproduced a mismatch | Exclude the candidate. A contradictory clear claim stops the run. |
| 1, last line `WITNESS: MATCH` | Independently verified a match | Clear the candidate, including a false objection. |
| Other | Inconclusive or failed check | Stop. |

## Inspect the result

The paths below are inside the job's `output` directory.

- Prefetch writes one numbered `input/packet.md`, `input/src/` and a SHA-256
  manifest. The runner verifies the packet and originals before use. Prefetch
  exclusions and packet limits apply during the run before any paid step. The files together must fit 300,000 bytes, line numbers included. Split a bigger job.
- A model reply may contain one JSON object, bare or inside one complete
  Markdown fence with three backticks and either no label or `json`.
  Outside prose and extra objects stop the run. The original reply stays on
  disk. `SUMMARY.md` and `result.json` record any fence removed for parsing.
  Job files and receipts still require plain JSON.
- A writer replies with exactly `status`, `edits` and `reason`. A `fix` must change
  content. Each edit has `file`, one-based original `line` and the replacement
  `text` including indentation. A newline within text adds a line. Empty text
  blanks a line. Duplicate targets fail. `unchanged` and `insufficient` require
  no edits. A reviewer uses `unchanged` for approval and `fix` for rejection.
- `plan.json`, `SUMMARY.md` and `result.json` record the plan, attempts, verdict,
  known costs, reservations and reported token totals. A probe reports input
  tokens only. Inspect `<stage>/<batch>/answers/` for raw replies and receipts,
  and `builds/<name>/check.log` for local checks. `w1`, `w2` and `retry` identify
  candidates, `reader` is a reader's own `unchanged` verdict, and `rung1`, `rung2` and so on
  appear in `gated`. A repair gets fresh `recheck` and, where required, `rechallenge`
  and `readjudicate` stages.
- Review `selected.patch` against the original files and compare evidence
  before accepting it. There is no apply, send or publish command.

Exit 0 means success, 2 invalid configuration or missing authorisation, 3 over
budget, 4 failed execution or invalid evidence, 6 unresolved work, 11 usage
limit and 12 failed load check. On a failed launch, inspect its `launch.log`
before spending again.

## Offline verification

Run `python -I -B test_workflow.py` for fixture-only tests. They use a trusted
Python stub with `--launcher`, the one-shot flags and local JSON receipts. Use
the default sibling `run_oneshot.py` for normal approved runs.
