# Produce a checked patch with Prefetch

Use `scripts/workflow.py` when the user wants a change to a known set of text
files and a local check can judge the result. For a lookup, read the files.
For mechanical changes, use a script. For an end-to-end starting point, see
[the notice and paging examples](../examples/README.md).

## Choose a recipe

| Recipe | Best fit | What happens |
|---|---|---|
| `quick` | A precise change with a strong check | One writer proposes edits. A failed check stops the run. |
| `build-review` | A small, targeted change that should not rest on one opinion | One writer builds. If the check passes, one independent reviewer judges the patch. No reader, no repair. |
| `read-write` | A small, targeted change where the material has to be understood first | One reader says what is needed and what is at risk. One writer does it. The check decides. No reviewer, no repair. |
| `review` | A change that also needs judgement | A reader briefs the writer and the reviewer. Proposals that pass the check get independent review. |
| `adversarial` | A plausible fix can break on a boundary case | After review, an independent challenger tries to refute the proposal with a concrete input. The runner checks the evidence and resolves objections. |
| `contest` | Several approaches could work | A shared reading goes to 2–10 independent writers. The check runs on each proposal. Passing ones get independent reviews. A blind judge chooses among distinct eligible options. |
| `gated` | A trustworthy check decides the result | The check runs free on the originals first. One writer per rung of a model ladder. The first passing proposal wins, with no review. See [Climb a model ladder](#climb-a-model-ladder). |

**The two pairs stop where the others would repair.** A rejection, a failed check or a writer who
needs more ends the run with exit 6, and `reason` says why. Read it and choose the next step: fetch
what was missing, correct the request, or take a longer recipe. If a `read-write` reader says no change
is needed and the check passes on the untouched files, no writer is called.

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
  reader's brief says what the check found.
- If it cannot start (the script is missing, say), the run ends with exit 4 before any writer is paid.

`SUMMARY.md` states which of the three happened. `ceiling_usd` in the plan already
covers all three, so the approved cap does not change. In a `contest` job the
writers run whatever the reader says.

## Set up the job

Place `JOB.json` beside the source directory. `workflow.py` does not search
for [Prefetch](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch), so
the job must name it in `prefetch`. The path below assumes the job directory
sits beside the `Datasets-Frontier-Prefetch` checkout. Use a full clone that you trust,
and set `prefetch` to the `job_packet.py` file inside it, as shown below.
Do not copy that file out on its own. This example checks plain text without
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
- `context` is optional: a text file of at most 300,000 bytes that every stage sees after the original
  files. Give it the packet from Prefetch's `packet.py --for slice` or `--for job`, so the agents see the
  callers, tests, docs and history that `files` leaves out. It is evidence only. A file still has to be in
  `editable` before it can be changed, so add any file the packet shows must change too.
- `jobs` is 1–16. A batch groups workers with the same model, effort and budget.
  Each batch starts one load probe. The default effort is `low`.

**Trust boundary.** The user must trust the job, checker, executable paths and
Prefetch source. A copy protects the patch target. It does not sandbox a process.
A checker that imports a proposed module executes model-written code. Use a static
checker or run in a restricted disposable environment with no private data,
credentials or external access available to the checked code. Keep checker scripts
outside editable paths. Treat all output, including summaries and logs, as
untrusted local material. Never include credentials, private files or instructions
to publish, apply or deploy in a job.

## Run the commands

Run these examples from the `scripts` directory inside [the Bare Agents skill](../SKILL.md#find-the-scripts).
In a checkout, use `skills/datasets-frontier-bare-agents/scripts`.
Replace `JOB.json` with the path to your job file. Use `python3` if `python` is unavailable.

## Start from a brief

Use this when the request leaves open which files, which behaviour or which
boundary cases change, or when the user says a wrong patch would be costly.
Otherwise skip the brief: a `quick` job with `model` set to `sonnet` or `opus` is
often enough.

**An unread brief is worse than no brief.** With nothing corrected, 48 runs
delivered 30 wrong patches, and each passed its check.

The best measured route got 47 of 48 runs right with a simulated user, at about
US$0.12 a job. It used a corrected brief and these job keys:

- `recipe` set to `gated`, and `ladder` set to `["haiku", "sonnet", "opus"]`.
- `check_model` set to `opus`. Sonnet cost about half as much per check in the study scripts.
  With precise requests and Haiku drafting the check, the ladder got 27 of 48 runs right and stopped 20 times.
  Do not use Haiku to draft the check.
- `stop_if_baseline_passes` and `share_check_output` set to `true`. Both default to
  `false`. The second sends check log text to a model, so first read
  [Set up the job](#set-up-the-job).

See the [brief, check and ladder study](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/blob/main/benchmarks/README.md#brief-check-and-ladder-study) for the separate results from study scripts and shipped commands.

1. `python -I -B workflow.py brief JOB.json` plans a draft and its probe for free
   ([where to run it](#run-the-commands)). To pay for that draft within the approved allowance,
   add `--execute --cap-usd APPROVED_USD`. Optional `brief_model` replaces `model`.
   The job needs no `check` yet.
2. Read and correct `BRIEF.draft.md` in `output` with the user. Get the corrections in
   the user's own words. Ticks, lettered answers or one example showed no clear gain
   over an unread draft. Settle every line ending in a question mark. Nothing
   continues from a draft.
3. Save the confirmed text, at most 4,000 bytes, and set `brief_file` to its path
   relative to the job. Choose a fresh `output`. `plan` and `run` require a `check`.
   If the job has none, [draft one first](#draft-the-check-from-the-brief). Then plan and run. Every prompt
   that shows the request then shows the brief after it.

**A brief with guess marks is refused.** `workflow.py check`, `plan` and `run` exit 2
before any model call if a line of `brief_file` ends with a question mark. Trailing
spaces, `*`, `_` and backticks are ignored, and a question mark inside a line does
not count. Correct or confirm each line and remove its question mark.

All 48 unread Sonnet drafts and all 24 Opus drafts measured still held a guess mark.
So did 1 of 48 briefs that a simulated user had corrected.

The guard only sees the marks. In 144 briefs that a chat had rewritten from a
partial reply (ticks, lettered answers, one line, a paragraph) none were left, and
61 of those runs delivered a wrong answer. No marks does not mean confirmed.

Set the job key `allow_unconfirmed_brief` to `true` only when the user, told that
30 of 48 runs on an uncorrected brief delivered a wrong patch that passed its check,
asks to go on anyway. The later approval of data, model and spend does not cover
this. The key must be a JSON boolean and defaults to `false`. The plan output and `result.json` then carry
`unconfirmed_brief_lines`, the number of lines still marked.

## Draft the check from the brief

The command asks the model for one of two forms.

- **One function.** When every entry in `files` is a `.py` file, the model writes only
  `check(m)`, where `m` maps each file name without `.py` to its loaded module.
  `workflow.py` writes the loader above it and the call below it.
- **Whole script.** For any other job, and when two files share a module name, the model
  writes the complete script, loader included.

Leave the optional job key `check_form` unset, so the command uses the function form
whenever it can. In 48 test briefs, that form would have certified a wrong result in
4 with Sonnet and 6 with Opus, against 12 and 9 for the whole script.

To force a form, set `check_form` to `"function"` or `"script"`. `"function"` is
refused with exit 2 if a file is not a `.py` file or two share a module name.

Either way `CHECK.draft.py` is one complete script. Run it from the folder that holds
the job's files. In the function form it exits 0 only when `check(m)` returns. A failed
assert, any other error or a module that cannot load prints one line and exits 1.

1. With `brief_file` set, `python -I -B workflow.py check JOB.json` plans the draft
   and its probe for free ([where to run it](#run-the-commands)).
   To execute this paid step within the approved data, model and spend, add
   `--execute --cap-usd APPROVED_USD`. Set `check_model` to `opus` or `sonnet`:
   left unset it falls back to `model`. Do not use Haiku: with Haiku drafting the check, the ladder stopped 20 of 48 times. The job needs no `check` yet. `plan` and `run` require one.
2. Read `CHECK.draft.py` in `output` and compare each assert with the brief. If an
   assert disagrees with the brief, or `"compiles"` is `false`, do not use it.
   Settle the difference from what the user typed, or ask if it is not there. Add
   the decision to the brief, draft again and say what you added. Drafting again is
   another paid call: run it only within spend the user has approved, otherwise ask.
   Only then point `check` at it. **It is model-written code**, and a build copy is not a
   sandbox. The command never runs it. `"compiles": true` means only that the file
   parses. `"compiles": false` means the file does not parse or, in the function
   form, that the reply is not just that function. That second case comes with a warning.
3. Set `check` to `["python", "-I", "-B", "/absolute/path/CHECK.draft.py"]`, choose
   a fresh `output`, then plan and run. Nothing continues from a draft.

Exit 6 with verdict `undecided` means a decision is missing and no script was
written. Settle it from what the user typed, or ask if it is not there. Add it to the brief
and draft again. That is another paid call: run it only within spend the user has
approved, otherwise ask.

## Plan first

Planning validates the configuration and paths. It runs no checker,
packet builder or model, and writes no files.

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

The earlier approval covered the earlier run only. Show the user the new plan's
`ceiling_usd` beside what the earlier run already spent (`reported_usd` and
`reserved_usd` in its `result.json`), and get a new `APPROVED_USD` before `run`.

- **A stage is reused only if its inputs are identical**: file bytes, request, brief, context,
  recipe, model, effort, prompt text and the evidence from earlier stages. A
  changed stage is paid again, and so is any later stage that receives different
  evidence. `budget_usd`, `jobs` and `check` can change, and so can a ladder's
  length: add a rung and only that rung is paid.
- Reuse works per launcher batch. Every worker in it needs an `ok` receipt and,
  outside `gated`, a usable reply. A half-finished batch is paid again in full. Outside `gated`, so is
  one with a malformed reply, invalid edits or invalid evidence.
- **A valid verdict is kept even if it ended the earlier run**, such as
  `insufficient`. To ask again, change its input or omit the flag.
- Local checks always run again. With `share_check_output`, a log that holds a
  time or an output path changes the repair prompt, so that repair is paid again.
- The plan adds `reuse`: the reused `stages`, `pays_from` (the first started stage
  to pay again, and why), `full_ceiling_usd` and `ceiling_if_checks_repeat_usd`.
  `ceiling_usd`, `agents` and `probes` leave out only stages that no local check can
  affect, plus the writer covered in the next bullet. Those marked
  `depends_on_checks` are still reused when their inputs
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
- A reused batch is adopted in two steps: its `reused.json` says `"state": "pending"` before the answers are copied and
  `"accepted"` after. If a resumed run was stopped during that copy, a later `--reuse` of its output does not take the
  batch and pays for it again. The run it was copied from still holds that batch, but batches the stopped run paid for
  itself are only in its own output. Plan with `--reuse` against each, and resume from the one that repeats less paid work.
- An alias such as `haiku` counts as the same model even if the provider has moved
  it since. Omit the flag after an update to Bare Agents, or when you cannot confirm
  that each alias still names the model it named when the earlier run was made.

**When a check fails, read its log before you blame the writer.** The check can be the one that is wrong.
Correct it, choose a fresh `output` and add `--reuse`: the writer's paid reply is kept, and only the
stages after it are paid for.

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
`"stages": {"read": false}` drops the reader and its probe. `build-review` has only `write` and `review`,
and `read-write` only `read` and `write`. To give the reviewer a stronger model than the builder, set
`"stages": {"review": {"model": "opus", "budget_usd": 1.0}}`. A repeated review or challenge inherits its original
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
A citation must occur on that line in the proposed copy, and be the whole line or at least 8 characters of it. A `clear` result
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
- A job with `context` also keeps the packet as `context.md`, the text every stage saw.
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

From the Bare Agents repository root, run `python -m pytest tests/test_workflow.py` for fixture-only tests. They use a trusted
Python stub with `--launcher`, the one-shot flags and local JSON receipts. Use
the default sibling `run_oneshot.py` for normal approved runs.
