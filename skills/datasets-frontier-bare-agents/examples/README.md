# Two small jobs to try

Run the examples from the root of the [Bare Agents checkout](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents#try-the-free-plan).
Place a trusted [Prefetch checkout](https://github.com/Achillesfeel/Datasets-Frontier-Prefetch) beside it or pass `--prefetch` explicitly.
Use a new job directory outside both checkouts.
Use Python 3.10 or newer. If the `python` command is not found, type
`python3` in its place in every command on this page. Both examples use
fictional inputs and the Python standard library.

## Prepare and plan for free

For an installed plugin or a copied skill, start in [the skill folder](../SKILL.md#find-the-scripts).
Drop the `skills/datasets-frontier-bare-agents/` prefix from
the script paths below and use a fresh, absolute job path outside the installation
in both commands. If needed, pass `--prefetch "FULL_PATH_TO/job_packet.py"` to
`prepare.py`. Use the file in a trusted Prefetch skill's `scripts` folder.

### Choose a public notice

This job asks two AI writers to rewrite one book swap notice, so one version
can be chosen. One writes for someone passing on a finished book, the other
for someone looking for a new read. Only `notice.txt` can change.
The checker compares three lines with
the original brief and checks the opening question. Reviewers still need
to judge the wording and spot any new promises.

```sh
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py notice ../notice-job
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan ../notice-job/JOB.json
```

### Repair a two-file regression

An archive skips its first full page of rows and drops its last partial page. The
review job must fix both functions. Its checker compiles both modules, then
evaluates just the permitted integer arithmetic against expected row ranges
for five page sizes. It never imports the candidate code.

```sh
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging ../paging-job
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan ../paging-job/JOB.json
```

Each preparation creates a fresh directory with `JOB.json`, `src/` and
`check.py`. Pick a new name for a second copy. Planning prints JSON and
writes no files.
Prepare again after moving the job or switching machines, as the job records
local paths.

`prepare.py` looks for Prefetch's `job_packet.py` in this order.

1. An explicit `--prefetch PATH/TO/job_packet.py` overrides discovery. If that file is missing, preparation stops.
2. An installed `datasets-frontier-bare-agents/2.8.13` looks for
   `datasets-frontier-prefetch/1.15.4` under the same marketplace folder.
   The current helper also recognises the layout names for 2.8.12 with 1.15.3, 2.8.11 with 1.15.2, 2.8.10 with 1.15.1, 2.8.9 with 1.15.0 and 2.8.7 with 1.13.2. Older standalone helpers may need an explicit `--prefetch` path.
3. In a combined checkout, `plugins/bare-agents` prefers `plugins/prefetch`.
   Other layouts keep the original sibling search order of `Datasets-Frontier-Prefetch`,
   `datasets-frontier-prefetch`, then `prefetch`.

If none holds the script, the command exits 2 and asks for `--prefetch`.
Use the explicit path for any other layout or version pair.

To try a checker by hand, copy the job's `src/` to a sibling directory
named `trial/`. From inside `trial/` run `python -I -B ../check.py`. The
initial copy should fail. Edit only the trial files and repeat. For example,
changing the date in an otherwise valid notice must fail. With 21 records
and 10 per page, the calculation must give three pages starting at rows 0, 10
and 20.

### Challenge a repair with a concrete case

Add `--adversarial` to ask a challenger to trace a difficult case after
review. A local script, `witness.py`, checks that case against the proposed
arithmetic and a separate reference calculation. It uses the trusted
`check.py` beside it. The proposed Python files are never imported.

```sh
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging ../challenge-job --adversarial
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan ../challenge-job/JOB.json
```

For two competing repairs, keep `--adversarial`, add `--contest` and
choose a fresh directory. Each reviewed finalist faces its own challenge.

```sh
python -I -B skills/datasets-frontier-bare-agents/examples/prepare.py paging ../contest-job --adversarial --contest
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py plan ../contest-job/JOB.json
```

The workflow supplies the complete challenge as JSON on standard input.
The witness reads `input`, `expected`, `observed` and `status`. The workflow
checks the source citation. A sample challenge against the initial files
is shown below.

```json
{
  "status": "challenge",
  "input": {"total": 2013, "size": 32, "page": 63},
  "expected": {"page_count": 63, "first_row": 1984},
  "observed": {"page_count": 62, "first_row": 2016},
  "file": "rows.py",
  "line": 3,
  "quote": "return page * size",
  "reason": "The starting row skips a full page and the count drops the partial page."
}
```

Use integers up to 1,000,000. The minimum total is zero. Size and page
start at one. `first_row` is always `(page - 1) * size`, even for a page past the end. To
try the witness offline, save the JSON as `case.json` beside `witness.py`.
From inside `trial/`, use PowerShell or the shell equivalent below.

```powershell
Get-Content -LiteralPath ../case.json -Raw | python -I -B ../witness.py
```

```sh
python -I -B ../witness.py < ../case.json
```

| Witness exit | What the workflow does |
|---|---|
| 0 | Fault found. The witness reproduced a mismatch. The workflow excludes the proposal. If the challenger said `clear`, the workflow stops for inspection. |
| 1, with `WITNESS: MATCH` as the last line printed | No fault found. The actual results match the reference. The workflow keeps the proposal eligible, even if the challenger predicted a fault. |
| 1 without that line, 2 or any other | Crash, invalid case or unsupported code. The workflow stops for inspection. |

The witness checks one case only, the `input` in the challenge. Exit 1 does
not prove the repair is correct. The local result appears in
`result/builds/witness-<candidate>/check.log` during a workflow run.

## Run only with approval

The plan lists the inputs, stages, check command and maximum spend in US
dollars. Each example job sets Haiku at US$0.30 per worker, and each
launcher batch adds a US$0.05 probe. The sample plans
allow up to US$2.70 for the notice or US$1.75 for the repair, including
probes and conditional steps. With a challenge, the sample ceilings are
US$2.45 for one repair and US$3.70 for the contest. Check the current `ceiling_usd` and get
approval for the files, model and total before launching. Replan after
any changes.

Only after approval, replace `APPROVED_USD` with the approved number and
choose one job. The number must be at least the plan's `ceiling_usd`. A lower
cap makes the run exit 3 before any paid call. A run can use paid Claude
access and runs the local checker.

```sh
python -I -B skills/datasets-frontier-bare-agents/scripts/workflow.py run ../notice-job/JOB.json --execute --cap-usd APPROVED_USD
```

For the repair, use `../paging-job/JOB.json` and its own approved limit.

Results go to `result/` inside the job directory, such as
`../notice-job/result/`. Read
`result/SUMMARY.md` and the check logs under `result/builds/`. A selected
change produces `result/selected.patch`. The originals stay in `src/`, and
the workflow has no apply command. A job runs once, because `result/` must
not already exist. Prepare a new directory for another attempt.
To keep the finished stages of a stopped run, change `output` in `JOB.json`
to a new folder instead, then add `--reuse` with the earlier `result/` path to
both `plan` and `run`. Stages whose inputs are unchanged are not paid again. See
[Resume after a stop](../references/workflows.md#resume-after-a-stop).
Review the selected patch and verify the check and recovery path before applying
an authorised change. Confirm specific permission for deletion or changes to
client or private data. Sending a notice or posting it needs separate approval.
