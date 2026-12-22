# Two small jobs to try

Start in the kit directory containing both `Datasets-Frontier-Prefetch/` and `Datasets-Frontier-Bare-Agents/`.
Use Python 3.10 or newer. Substitute `python3` if needed. Both examples use
fictional inputs and the Python standard library.

## Prepare and plan for free

### Choose a public notice

Two writers approach the same book swap from different angles. One speaks to
someone passing on a finished book, the other to someone looking for a new
read. Only `notice.txt` can change. The checker compares three lines with
the original brief and checks the opening question. Reviewers still need
to judge the wording and spot any new promises.

```sh
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/examples/prepare.py notice notice-job
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/scripts/workflow.py plan notice-job/JOB.json
```

### Repair a two-file regression

An archive skips its first ten rows and drops its last partial page. The
review job must fix both functions. Its checker compiles both modules, then
evaluates just the permitted integer arithmetic against expected row ranges
for five page sizes. It never imports the candidate code.

```sh
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/examples/prepare.py paging paging-job
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/scripts/workflow.py plan paging-job/JOB.json
```

Each preparation creates a fresh directory with `JOB.json`, `src/` and
`check.py`. Pick a new name for a second copy. If the two skills are installed
separately, add `--prefetch PATH/TO/job_packet.py` to the preparation command.
Prepare again after moving the job or switching machines, as the job records
local paths.

To try a checker by hand, copy the job's `src/` to a sibling directory
named `trial/`. From inside `trial/` run `python -I -B ../check.py`. The
initial copy should fail. Edit only the trial files and repeat. For example,
changing the date in an otherwise valid notice must fail. With 21 records
and 10 per page, the browser must show three pages starting at rows 0, 10
and 20.

### Challenge a repair with a concrete case

Add `--adversarial` to ask a challenger to trace a difficult case after
review. A local script, `witness.py`, checks that case against the proposed
arithmetic and a separate reference calculation. It uses the trusted
`check.py` beside it. The proposed Python files are never imported.

```sh
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/examples/prepare.py paging challenge-job --adversarial
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/scripts/workflow.py plan challenge-job/JOB.json
```

For two competing repairs, add `--contest` to the preparation command and
choose a fresh directory. Each reviewed finalist faces its own challenge.
The sample ceilings are US$2.45 for one challenged repair and US$3.70 for
the challenged contest. Check the plan before spending.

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
start at one. The row offset is defined even for a page past the end. To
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
| 0 | A mismatch was reproduced. Exclude the proposal. If the challenger said `clear`, stop for inspection. |
| 1 | The actual results match the reference. Keep the proposal eligible even if the challenger predicted a fault. |
| 2 | Invalid case or unsupported code. Stop for inspection. |

Only this input has been checked. The local result appears in
`result/builds/witness-<candidate>/check.log` during a workflow run.

## Run only with approval

The plan lists the inputs, stages, check command and maximum spend in US
dollars. The default Haiku limit is US$0.30 per worker. The sample plans
allow up to US$2.70 for the notice or US$1.75 for the repair, including
probes and conditional steps. Check the current `ceiling_usd` and get
approval for the files, model and total before launching. Replan after
any changes.

Only after approval, replace `APPROVED_USD` with the agreed number and
choose one job. A run can use paid Claude access and runs the local checker.

```sh
python -I -B Datasets-Frontier-Bare-Agents/skills/datasets-frontier-bare-agents/scripts/workflow.py run notice-job/JOB.json --execute --cap-usd APPROVED_USD
```

For the repair, use `paging-job/JOB.json` and its own approved limit. Read
`result/SUMMARY.md` and the check logs under `result/builds/`. A selected
change produces `result/selected.patch`. The originals stay in `src/`.
Get separate permission before applying a change, sending a notice or
posting anything.
