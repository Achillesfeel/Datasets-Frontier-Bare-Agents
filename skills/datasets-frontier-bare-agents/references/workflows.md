# Produce a checked patch with Prefetch

Use `scripts/workflow.py` when the user wants a change to a known set of text
files and a local check can judge the result. For a lookup, read the files.
For mechanical changes, use a script. For an end-to-end starting point, see
[the notice and paging examples](../examples/README.md).

## Choose a recipe

| Recipe | Best fit | What happens |
|---|---|---|
| `quick` | A precise change with a strong checker | One writer proposes edits. A failed build stops the run. |
| `review` | A change that also needs judgement | A reader briefs the writer. Build passing proposals get independent review. |
| `adversarial` | A plausible fix can break on a boundary case | After review, an independent challenger tries to refute the proposal with a concrete input. The runner checks the evidence and resolves objections. |
| `contest` | Several approaches could work | A shared reading goes to 2–10 independent writers. Each proposal gets a build. Passing ones get independent reviews. A blind judge chooses among distinct eligible options. |

All recipes finish locally. The runner repeats the check on a fresh copy before
emitting a patch. A passing unchanged proposal produces a summary without a patch.
A review, adversarial or contest job can try **one repair in total**, only when no
proposal qualifies. It uses a concrete rejection or a failed build, starts again
from the original files and repeats the checks. Missing evidence alone does not
trigger a paid repair. Reviewers never see a writer's explanation. The contest
judge sees unnamed patches and can choose only an existing option. With a sole
option, or identical eligible patches, there is no judge call.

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
  `editable`, both relative to `root`. Each entry must already exist. The runner
  edits only listed lines. Use a non-empty placeholder for a new draft.
- `editable` defaults to `files`. List trusted reference files and tests in
  `files` only, with an explicit `editable` subset for changes.
- Choose a fresh `output` outside `root`. Another attempt needs another directory.
  Keep the prior attempt and compare its summary. Discarding a proposal needs
  no reverse patch.
- `check` is a trusted argument list, run without a shell in each candidate's
  copy of the listed files. Use a program on PATH or a path relative to the job.
  Write `python3` if `python` is not on PATH.
  **Other arguments are passed literally**. Relative paths inside those arguments
  resolve in the candidate copy. Use an absolute path for external checker scripts.
  Exit zero means pass. `check_timeout` defaults to 60 seconds per local check.
- A failed check sends its exit code to the repair worker. Set
  `share_check_output` to `true` only if the last 2,000 log bytes are safe to send.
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

## Plan first

Run these commands from the Bare Agents scripts directory,
`skills/datasets-frontier-bare-agents/scripts`, and substitute the
job path. Planning validates the configuration and paths. It runs no checker,
packet builder or model, and writes no files.

```sh
python -I -B workflow.py plan JOB.json
```

Check the inputs, account, models, instructions and total with the user.
`ceiling_usd` includes every possible worker budget and a US$0.05 probe per
launcher batch. This conservative sum includes conditional branches even when
they cannot run together. Check the current output after editing the job.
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
`repair` and `contest`. A repeated review or challenge inherits its original
settings. Model names and efforts follow [the launcher](commands.md).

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
argument list using the same conventions as `check`. This replaces the paid
adjudicator and checks **every** challenge, even a clear prediction. It receives
the challenger object on standard input as UTF-8 JSON, in another fresh copy.
Derive the right answer independently from the input. Validate the input and
handle all errors explicitly. Reserve exit 1 exclusively for a verified match.

| Witness exit | Meaning | Action |
|---|---|---|
| 0 | Reproduced a mismatch | Exclude the candidate. A contradictory clear claim stops the run. |
| 1 | Independently verified a match | Clear the candidate, including a false objection. |
| Other | Inconclusive or failed check | Stop. |

## Inspect the result

The paths below are inside the job's `output` directory.

- Prefetch writes one numbered `input/packet.md`, `input/src/` and a SHA-256
  manifest. The runner verifies the packet and originals before use. Prefetch
  exclusions and packet limits apply during the run before any paid step.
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
  candidates. A repair gets fresh `recheck` and, where required, `rechallenge`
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
