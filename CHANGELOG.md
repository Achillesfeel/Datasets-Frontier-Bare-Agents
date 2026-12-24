# Changelog

## 2.8.3

- The skill description now names the ways people ask for agents: a budget, a swarm, one-shots, or a number of agents on a named model. No script changed.

## 2.8.2

- **Behaviour change:** one one-shot run at a time may use an answers folder. A second is refused with exit 5 before it spends. Two at once could delete and overwrite each other's paid answers.
- **Behaviour change:** a challenger's or adjudicator's quote counts only when it is the whole cited line or at least 8 characters of it. A single letter used to pass.
- **Behaviour change:** `synthesis_check.py` prints `CASE DIFFERS` when a claim and its row name paths that differ only by upper and lower case. Paths with a drive or a share are Windows paths and are still compared without case.

## 2.8.1

- Every page now covers the two pairs, the job key `context` and Prefetch's one-command fetch: the README, the full guide, the workflow, command and chain pages, and the plugin description. 2.8.0 described them on the skill page and in parts of two reference pages.
- The guides say what to do when a check is wrong: correct it and add `--reuse`, which keeps the paid build.
- No script changed, except the version pair the example job maker looks for.

## 2.8.0

- **New: two pairs in `workflow.py`** for a small, targeted job. `build-review` is one builder and one independent reviewer. `read-write` is one reader and one writer. Each is two calls with no repair. When it stops, `reason` says why.
- **New: the job key `context`** gives every stage the packet Prefetch fetched for the job: callers, tests, docs and history beside the original files. `--reuse` pays again when it changed.
- **Behaviour change:** one-shots run with prompt caching off. Each makes one call and never reads its cache back, and on a subscription Claude Code writes the 1-hour cache at twice the price of plain input. The same 15,300-token packet on Sonnet cost $0.062 before and $0.031 after, at list price, in one run each. `DISABLE_PROMPT_CACHING=0` with `--pass-env DISABLE_PROMPT_CACHING` turns it back on. Whether plan limits count cache writes the same way is not documented. The budget table in the guides comes from runs with the cache on, so it is on the high side for one-shots.
- The skill opens with how to match the shape to the job, and the orchestrator is back near the front.

## 2.7.3

No script changed, except the version pair the example job maker looks for. The guides now carry figures from 60,851 recorded runs:

- Which model to start with, from runs on the same 12 jobs, and what one correct answer cost.
- A budget for each packet size. Running out of budget was the main way a one-shot failed.
- What a tool worker costs as its turns add up.
- Corrected times for one-shots. The old table said 99 in 100 finish within 65 seconds. Opus takes up to 140 and Fable up to 480.

## 2.7.2

- **Behaviour change:** a reply whose JSON is cut off or broken in its outer object now gives no answer. An object nested inside it is no longer taken as the answer.
- **Behaviour change:** in a chain, an edit's `before` text must match whole lines of the file. Missing indentation or trailing spaces are still tolerated. Text found only inside a longer line is dropped.
- **Behaviour change:** a witness counts as a match only when its whole last line is `WITNESS: MATCH`. A traceback that merely ends in those words no longer approves a patch.
- **Behaviour change:** a chain tier's `jobs` must be a whole number. "3", 2.0 and true are refused at start with exit 2.
- On Windows with an npm claude.cmd shim, a system prompt that cmd.exe would read again is refused (exit 2), including under --plan, instead of running with tools on and no budget cap.
- A failed or interrupted write keeps the earlier result, answer, settings or state file whole.
- The guides, README, benchmark page and earlier change notes were corrected against the code, mostly approval, resume, retry and stop conditions.
- 82 smaller fixes are listed below. They have been run on Windows only.

  <details><summary>The 82 fixes a user can notice</summary>

  - benchmarks/score.py now scores any complete set of assignments when pairs are added to or removed from pairs.json, instead of refusing unless there are exactly 288 rows.
  - benchmarks/score.py no longer counts a row with an invalid verdict as an accepted proposal, so accepted, rejected and invalid counts cannot overlap.
  - The notice example's check now accepts a notice.txt or brief.md saved with a UTF-8 byte-order mark (Windows Notepad, PowerShell Out-File) instead of rejecting a valid opening question.
  - prepare.py now removes the destination folder it created when preparing a job fails or is interrupted, so the same command can be rerun without deleting anything by hand.
  - prepare.py no longer exits 1 with a UnicodeEncodeError when the destination path has characters outside the console code page; those characters are printed as backslash escapes and the exit code is 0.
  - A full disk ("Disc quota exceeded"), Windows "Not enough quota", a browser QuotaExceededError or a file size, memory, depth, open files or recursion "limit reached" message is no longer reported as a model usage limit.
  - When Bedrock or Vertex is switched on, or a proxy or extra CA variable is set, the launcher now prints once which of those variables it did not pass to workers and that --pass-env NAME adds them.
  - --model now accepts full IDs such as claude-3-5-haiku-20241022 and claude-3-5-sonnet-latest, Bedrock IDs such as us.anthropic.claude-sonnet-4-20250514-v1:0 and Vertex IDs such as claude-sonnet-4@20250514.
  - A usage limit is now recognised when its error message contains a Unicode line separator (U+2028, U+2029 or U+0085).
  - A worker whose start is interrupted by Ctrl+C or a stop signal is now stopped and no longer keeps running after the launcher exits.
  - On Windows without a job object, processes that a finished worker started itself are now stopped when the worker ends.
  - When the bridge exits 2 on a request, bridge_batch.py now says the bridge did not take this form of request and may be an older Prefetch, and quotes only the first line it printed instead of 300 characters of its usage text.
  - When the holder is live but busy, bridge_batch.py now marks that one request REFUSED with a note to ask again and not start a second holder, and carries on with the rest, instead of stopping the batch with exit code 3 as if the index were not live.
  - bridge_batch.py now prints each answer as soon as it has it, so a run stopped by Ctrl-C or a time limit keeps the answers already obtained.
  - On Linux, calibrate.py no longer reports running on battery when the battery says it is charging and the only supplies reporting are idle USB or wireless ports.
  - The calibrate.py probe now makes every worker start spinning together, so a throttled machine with many processors or slow process start is no longer read as healthy.
  - If the probe's workers do not all start within 30 seconds, the report's probe gains started_together: false and a note says throttling may be missed.
  - When free memory is below the 2000 MB reserve plus 300 MB for one agent, calibrate.py says every setting is 1 as a floor instead of claiming the reserve is left spare, and --volume repeats that note on stderr.
  - The report's example sentence is now built from the reference figures the settings are scaled from.
  - On Windows, writing a result waits up to about a second for another program to let go of the file before failing.
  - A fix whose text adds a control character the file does not already contain is refused as invalid replacement text.
  - A check or witness command that cannot start no longer leaves a build folder that makes the next try fail.
  - A witness command that never reads a large witness is now stopped at the timeout on Windows.
  - The witness is passed to its command as a file and no witness.json is kept in the build folder.
  - Ctrl-C during a check now stops the processes the check started, not only the check itself.
  - On Linux and macOS, a second Ctrl-C or a failed process listing while a check is being stopped no longer leaves its processes frozen.
  - An edit block's `=== EDIT` and `=== END` markers now count only at the start of a line, so replacement text that mentions `=== END` mid-line is no longer cut short.
  - State files, reports and applied pages are written to a hidden temporary file and moved into place, so an interrupted or failed write keeps the earlier file.
  - A state file that another program holds open on Windows is rewritten in place when the move is refused.
  - apply retries briefly when a target file is held by another program, and reports a read-only file at once as NOT APPLIED.
  - Writing through a linked state or report file now updates the file the link points at instead of replacing the link.
  - A bridge.py whose `call` does not take (index, path, payload) is now run one process per pick instead of failing every pick, and a `call` result that is not a dict is counted as a bridge failure.
  - The bridge code that runs in-process is exactly the text that was checked, even if bridge.py is rewritten meanwhile.
  - File text quoted inside an edit block, including quoted `=== EDIT` lines and whole example blocks, is no longer counted as the writer's own NOTE or VERDICT lines.
  - A config whose `editable` is not a list of dot-prefixed endings now stops with exit 2.
  - A rules file that cannot be read or is not UTF-8 is reported as the rules file, and a filesystem error on a source file is reported as 'cannot read the source files'.
  - An output folder inside the source root no longer blocks resume or apply: a folder or glob entry skips the chain's own output once it holds progress.json. Any other output folder that holds inputs is still refused.
  - An absolute glob pattern in a slice stops with the exit-2 config message, not a traceback.
  - A glob entry that also matches folders takes only the files.
  - A completed stage whose file is missing or locked is reported as 'incomplete or changed', and a missing snapshot file as 'Start from w1', not a traceback.
  - A receipt holding a raw U+2028, U+2029 or U+0085 is read as one receipt.
  - A failed w4 launch prints the end of launch.log before 'incomplete deciders'.
  - A pick whose line number has more than 9 digits is dropped.
  - A pick with no line number is accepted only when its words occur exactly once in the file.
  - In bridge mode a busy holder, an answer that takes more than 120 s, or a bridge process that cannot start drops and counts that one pick and the run goes on.
  - An edit block with an empty `id:` or `rule:` line is no longer thrown out with "the path is not one of the files".
  - A decider reply that quotes a `=== FINAL` line inside an edit no longer stops the whole run; the report starts at the last marker that has text after it.
  - If the decisions cannot be moved into final/ (for example a file is held open on Windows), the run stops with exit 4 and a STOPPED.md instead of a traceback.
  - When a run dies from Ctrl-C, a full disk or another unexpected error, STOPPED.md is still written with the money reported so far, and the stage that was running is shown as unknown cost.
  - `apply` now takes the output folder's lock, so a second `apply` or `run` on the same folder at the same time exits 2 with "another run is using the output folder".
  - If APPLY.md cannot be read or written, `apply` warns on stderr, still prints what was applied and what was not, and exits 1 or 0 instead of 2.
  - `run_oneshot.py`: the load-check probe never gets a higher budget than --budget-usd.
  - `run_oneshot.py`: a packet more than twice the size one agent can take is refused by its file size without being read, in a run and under --plan.
  - `run_oneshot.py`: --plan reports a packet it cannot read on stderr with exit 2 instead of a traceback.
  - `run_oneshot.py`: a failed answer write no longer empties an earlier answer; answers are written beside the target and moved over it when whole.
  - `run_oneshot.py`: a usage limit is recognised anywhere in an error message and in incomplete answers, so the run stops with exit 11.
  - `run_oneshot.py`: an unwritable probes.jsonl no longer hides the probe's cost and error behind a traceback, and no packet is then sent.
  - `run_oneshot.py`: a row appended to results.jsonl after a half-written line starts on its own line.
  - `run_oneshot.py`: an error while printing a progress line, or a link loop at an earlier answer, no longer cancels the queued packets.
  - `run_tool_worker.py`: a settings.json that cannot be read or parsed is now reported with its path, and a non-object file is refused before skill discovery is paid for.
  - `run_tool_worker.py`: a folder's settings.json and result.json are written to a temporary file and moved into place, so a full disk or an interrupt no longer leaves them empty or cut off.
  - `run_tool_worker.py`: a row inferred from the turn count now reports tool_calls that match its refusal count.
  - `run_tool_worker.py`: an earlier run's result.json and stderr.txt are moved to prev-result.json and prev-stderr.txt while a new worker runs, removed when it finishes, and put back if the worker never started.
  - `run_tool_worker.py`: a worker that fails after its process started is reported as 'the worker failed while it ran' with cost unknown instead of 'could not start the worker' at cost 0.
  - `run_tool_worker.py`: a folder that cannot be prepared for a new result is reported as 'not sent' at cost 0 and keeps its earlier answer.
  - `run_tool_worker.py`: --skill pointing at a drive or share root is refused.
  - `run_tool_worker.py`: if the workers' settings file cannot be written, no worker starts (exit 5), and the temporary settings file is removed however the launch ends.
  - `run_tool_worker.py`: a rerun with --skill now clears a plain file or an old copy holding read-only files where the skill is copied.
  - A drafted function check now loads job files that sit under folders such as .github or v1.2 instead of failing every candidate with "cannot load".
  - A drafted check wrapped in a code fence whose closing fence is longer than the opening one is now unwrapped instead of being kept as unusable.
  - A budget or cap written as an integer too large to be a number of dollars is refused with "expected a positive USD amount" instead of a traceback.
  - Unconfirmed brief lines are found by splitting at LF only, so a question mark before a pasted line separator, form feed or lone CR inside a line is no longer reported as a guess.
  - check_timeout above 86400 seconds (one day) is refused when the job is loaded, before any spend, instead of crashing on Windows once the check starts.
  - The prompt lists editable paths with non-ASCII letters as they are spelled on disk instead of as \u escapes.
  - Challenge packets and citation checks number lines at LF only, so a file holding a form feed, lone CR or Unicode line separator is numbered as writers' edits number it; for such files an earlier challenge is not reused.
  - An adjudication that writes a disputed number back in another form (2 for 2.0, 1000 for 1e3) is no longer rejected as a changed input, and expected 1 against observed 1.0 now counts as equal.
  - Challenge line numbers now break at LF only: a form feed, lone CR or U+2028 inside a line no longer starts a new line in the challenge payload, its size check or the citation check.
  - A file that is not UTF-8 now stops a challenge run with a reason naming the file, where it used to give a bare codec message.
  - On Windows, Ctrl-Break now stops a run as Ctrl-C does, with the launcher stopped and the spend reported.
  - A run that fails or is interrupted before it starts no longer leaves an empty output folder that makes every retry fail with "File exists".
  - A second Ctrl-C or stop signal while the report is being written no longer loses result.json, SUMMARY.md and the verdict line.
  - A finished run whose stdout is closed, or whose report fails, now keeps its own exit code and prints "workflow: report not finished" on stderr, where it used to exit 2.

  </details>

## 2.7.1

- **Behaviour change:** `--reuse` does not match reader stages from runs made before 2.7.1. Those reader stages run again and are paid for again. The reader is now asked for its requirements and risks instead of a brief reason.
- When the cost records of a finished batch cannot be read, the workflow report now counts the batch's start-up check and every worker at their full budget, marked as unknown cost. Before, it left them out.
- 40 smaller fixes are listed below. Each code fix has a test that failed before the fix.

  <details><summary>The 40 fixes a user can notice</summary>

  - The tool worker launcher now writes result.json and stderr.txt as new files, never through a link, and keeps a worker's own file of that name as worker-<name>.
  - When the bridge is loaded in process, `bridge_batch.py` now prints the parts so far and exits 3 if the holder cannot be reached, and keeps a refusal's reason when the bridge gives it on standard error or as its exit message.
  - The calibrate.py launcher notes now say which kind of agent they are for, name every setting above 16 and give the real number of launches, and --volume says on stderr when it prints less than the full setting.
  - The calibrate.py help now says that container, control group and CPU affinity limits are read on Linux only, and that on Windows and macOS you should choose a lower --jobs yourself if such a limit applies.
  - A timed-out worker's result.json now always keeps its timed-out fields.
  - When a job allows an unconfirmed brief, every stage prompt now names the unconfirmed lines as guesses, and the check drafter is no longer told to assert them.
  - On Linux and macOS, cleaning up after a finished worker no longer kills an unrelated process group when a new process is found to have taken over the worker's process id.
  - The usage line and examples of bridge_batch.py now use `python3`, which stock Linux and macOS have, and say to type `python` on Windows.
  - calibrate.py now reads mains power and Low Power Mode on macOS, so a Mac laptop in Low Power Mode gets halved settings and one on battery gets the plug-in note.
  - Files reached through a symlink inside the root are now refused with a message that names the symlink instead of claiming the file changed, and a check that replaces its build folder with a link is detected.
  - run_oneshot.py now refuses a packet file given twice under different letter case or Unicode forms on macOS (unless the file has several hard links), and says when a packet path is not a regular file instead of calling it missing.
  - run_oneshot.py now checks that the answers folder can be written to, and that a default one in a shared folder such as /tmp is not another user's, before it pays for the load check.
  - run_oneshot.py no longer deletes or overwrites a packet whose path matches another packet's answer file, even in a different case or Unicode form: that answer gets a numbered name, and a directory blocking an answer path is now reported as such.
  - A worker whose stderr cannot be written as UTF-8 no longer stops the other workers, whether it finishes or times out. Each such character is saved as a question mark in stderr.txt.
  - Drafted acceptance checks now load files in subfolders on Python 3.9, and a job file named like a standard library module still does not replace that module for its neighbours.
  - On a Mac without the Command Line Tools, a check that uses the /usr/bin/python3 install stub now stops the run before a writer is paid for, instead of counting as a failing baseline.
  - Run summaries and stop reasons now name the signal when a check, witness or launcher was killed by one, for example "Exit -9 (killed by SIGKILL)".
  - The example job maker, prepare.py, no longer crashes at startup when the skill is installed close to the filesystem root; it now shows help and asks for --prefetch as documented.
  - When `bridge_batch.py` runs the bridge as separate processes and one does not answer in time, it now prints the answers it already has and stops with exit code 3 instead of waiting again for every remaining request.
  - The recipe list in the bare agents skill now includes `gated`, the recipe the measured route recommends.
  - The chain guide now says reviewers and deciders are counted only for workflows with edits, and that only scheduled deciders must succeed.
  - The recovery notes in the command guide now point to `--reuse PRIOR_OUTPUT` for continuing a stopped `workflow.py` job.
  - The model table in the full guide now tells readers to send the wider packet only once, and to send it for `needs_context` answers too, matching the detached orchestrator instructions.
  - The workflow guide now says that it is the reader's brief, not the user's `brief_file`, that reports a failed check to the writer.
  - The workflow guide now says that the usable-reply condition for reusing a batch applies only outside `gated`.
  - The workflow guide now says that the resume ceiling also leaves out the writer after a reader's `unchanged`.
  - When the Windows taskkill fallback stalls or cannot run, the launcher stops waiting after 15 seconds at most, warns, and still stops the worker itself.
  - If stopping one worker fails during shutdown, the launcher still stops all the others before it reports the error.
  - When the live index is not live, bridge_batch.py now gives the bridge's reason on one line of standard error, even if the bridge printed several lines.
  - On Windows, when `apply` cannot replace a read-only file, it now reports the original error and no longer leaves a `.tmp` file beside it.
  - With a recursive --glob and no --out-dir, answers and logs left in the default answers folder by an interrupted run are no longer sent as packets when the first packet has a name like an output file.
  - A user settings file whose hooks.PreToolUse is not a list now gives a warning that no guard hooks from it apply to the workers.
  - With --skill and a single working folder, the launcher no longer reads and hashes the whole .claude folder before it lists the skills.
  - run_tool_worker.py now refuses a --timeout longer than the platform can wait for, at the start, with a usage error.
  - A run_tool_worker.py --confirm-count that does not match the number of folders now stops the run with exit code 5, even for a small number of folders.
  - The --help text of workflow.py now says it writes a draft or a proposed patch and never applies it.
  - Ctrl+C now ends a run as interrupted even when the cost records cannot be read, and the report reserves the whole batch's budget.
  - The summary no longer says that no writer was called when the reader's verdict did not hold and a repair was needed.
  - A drafted brief with no guessed lines no longer gets the message that each one must be corrected or confirmed.
  - A usage limit is recognised as `RateLimitError` or `too many requests` too. A line number, a duration, a disk quota or an overloaded function no longer counts as one.

  </details>

## 2.7.0

- **Behaviour change:** run_tool_worker.py reports a tool call as refused only when Claude Code or a guard hook refused it. A command that ran and failed, for example with the operating system's 'Permission denied', no longer counts.
- **Behaviour change:** Update scripts and tests that match the `## Request N: <do>` header exactly. bridge_batch.py now ends each header with a per-run `[TOKEN]` and prints each REFUSED reason on one line. Quoted content or an echoed path can no longer forge a header or a verdict line.
- **Behaviour change:** When the bridge refuses, crashes or times out on a pick, run_chain.py now drops that pick, counts it with its reason in the summary and in w1/bridge_failures.json, and carries on instead of silently discarding it or dying with a traceback.
- **Behaviour change:** A check or witness that runs past the timeout now has its whole process tree stopped and is recorded as a failed check with `check_exit` set to the string "timeout", instead of ending the run with a traceback.
- **Behaviour change:** in the one-function form, `workflow.py check` accepts one bare `def check(m):` and nothing beside it. A line beside it runs when the script loads and could make the check pass for every patch. All 100 one-function drafts saved from earlier runs meet the rule. A draft that does not is saved with `compiles` false and a warning.
- **Behaviour change:** a `witness_check` clears a candidate only with exit 1 and `WITNESS: MATCH` as its last printed line. A Python script that crashes also exits 1, so a broken witness used to approve the patch. Add that line to an existing witness script.
- **Behaviour change:** `run_tool_worker.py --skill` exits 5 before copying or starting anything when a worker's `.claude`, its `skills` folder or its `settings.json` is a link. It used to switch skills off in the project the link pointed to.
- A second review fixed 136 more faults: in the code, in the guides, in the way the two tools meet, and in running on Linux and macOS. Each code fix has a test that failed before it. The Linux and macOS cases were simulated on Windows. They have not been run on Linux or macOS.

  <details><summary>The 85 other fixes a user can notice</summary>

  - apply now reports a target file that cannot be read as UTF-8 or cannot be written as NOT APPLIED, carries on with the remaining edits, writes APPLY.md and exits 1 instead of stopping with exit 2.
  - Line edits now count lines by LF only, matching the packet numbering, so a form feed, lone CR, U+2028 or similar character in a file no longer shifts an edit onto the wrong line.
  - bridge_batch.py now gives a request that fails unexpectedly (a bridge timeout, a process that cannot start, or an answer missing a field) a REFUSED part and carries on with the rest, instead of dying with a traceback and losing the answers already gathered.
  - Each row in results.jsonl now carries a run_id shared by all rows of one run, so rows left by an earlier run into the same out dir can be told apart from the current run's rows.
  - A run stopped by an I/O error without an OS message now reports the error type instead of "None (I/O)", prints the full message to stderr, and no longer crashes when the error names a file descriptor or bytes path.
  - A worker that stops with "You've hit your limit" (no word between "your" and "limit") is now reported as a usage limit instead of an ordinary failure.
  - Worker output that is too deeply nested to parse is now treated as not JSON by limit_hit and probe instead of crashing with a RecursionError.
  - On Windows a worker now receives its prompt with the line ends exactly as written, instead of every \n being sent as \r\n.
  - A stop signal that arrives while a finished worker is being cleaned up no longer lets processes the worker left behind keep running.
  - run_tree now stops leftover processes that hold a finished worker's output pipes open and returns the worker's answer and exit code, instead of waiting out the full timeout and reporting a timeout.
  - bridge_batch.py now reports a requests file nested too deeply to parse as not readable JSON and exits 2, instead of ending with a RecursionError traceback and exit 1.
  - calibrate.py now prints its settings with a note, instead of crashing, when the timed probe cannot start a process pool (for example in sandboxes with no sem_open or /dev/shm).
  - A model reply or JSON file nested too deeply to parse is now rejected with a ValueError like any other malformed reply, instead of aborting the run with a RecursionError.
  - `--contract` reports a blank `answer` as a contract error when the status is `complete`. A `needs_context` or `cannot_answer` reply may leave it empty.
  - A packet that is not valid UTF-8 is still sent, but its results row and the progress output now warn how many byte sequences were replaced with U+FFFD.
  - run_oneshot no longer saves the CLI's own error message (usage limit, prompt too long) as NAME.answer.md or lets it overwrite an earlier answer; the message stays in the row's error.
  - run_oneshot.py now reports a failed answer write in the row's error even when the run also ended with no result, an incomplete answer or an agent error.
  - run_oneshot.py now prints a one-line error and exits 2, instead of a traceback, when the answers folder cannot be created or a packet disappears before launch.
  - run_oneshot.py no longer deletes an earlier run's answer and .recovered.json for packets that are not started because the usage limit was hit.
  - A closed stderr pipe (for example `2>&1 | head`) no longer cancels the remaining packets: progress lines that cannot be written are dropped, and the run still writes every row and returns its normal exit code.
  - run_tool_worker.py --skill now reads a worker folder's .claude/settings.json saved with a UTF-8 BOM, and stops with a clear "no worker started" message naming the file (exit 5) instead of a traceback when that file or its skillOverrides is not a JSON object.
  - A --control file holding JSON nested too deeply to parse now gets one warning and keeps the last good values instead of crashing the wave and stopping every running worker.
  - run_tool_worker.py: a worker that cannot be started (for example because its folder was removed while it waited) now gives one failed row and the wave carries on, instead of a traceback that stopped every running worker.
  - run_tool_worker.py now refuses two --dirs entries that are the same folder under different spellings (for example another letter case on a case-insensitive macOS volume) instead of starting two workers in it.
  - run_tool_worker.py --skill now replaces any link or old copy at a working folder's .claude/skills/<name> before copying, so a skill copy never writes outside the working folder or keeps stale files.
  - run_tool_worker.py now writes each finished worker's --out line before printing its progress line, so a closed or broken stderr no longer loses the row.
  - A hang-up or plain `kill` during the start-up probe now exits normally, stopping the probe's process tree and removing the temporary guard settings file.
  - A failing baseline check launched as Python with -X, -W, -m or -c is no longer misreported as a check that could not start because of a message its child processes printed.
  - A root or output refused because its path differs from its real path (a link, a Windows short name or a mapped drive) now gets a message that names those causes and shows the real path to use.
  - Planning with --reuse no longer stops with a raw JSON error when an earlier ladder packet's evidence line is damaged; the batch is treated as unusable and reported under pays_from.
  - With --reuse, a plan no longer marks a write stage as reused when the check on the untouched files, which costs no model call, overruled that stage's reader. If the check result differs on the next run, the run pays for the writer within the plan's `ceiling_usd` instead of stopping with "planned reuse of write failed".
  - A challenge job whose challenge prompt cannot fit, estimated from the original files, now stops with "challenge prompt too large" before any paid call instead of after read, write and review are paid.
  - A writer whose edits cannot be applied is now recorded as that candidate's failure, so the other paid writers in a contest are still built and reviewed; the run still stops with exit 4 when no candidate reaches a check.
  - A ladder rung whose check was interrupted before it finished is now reported as interrupted instead of failed in result.json and SUMMARY.md.
  - A trusted check that hits its timeout is now shown as "Timed out" in the SUMMARY.md Attempts table and carries a `timeout` value on its result.json stage entry, instead of looking like a run the user interrupted.
  - A failure to write result.json or SUMMARY.md at the end of a run now warns on stderr and keeps the run's own exit code and stdout verdict line instead of exiting 2 as an invalid job.
  - A stop signal or Ctrl+C that arrives while a worker is being started no longer leaves that worker running untracked.
  - On Linux and macOS, SIGQUIT (Ctrl+\ or `kill -QUIT`) now stops the launcher's workers and exits cleanly, as SIGTERM and SIGHUP already did, instead of leaving them running.
  - calibrate.py now recognises the Linux platform profiles "balanced-performance" (not battery saver) and "quiet" (battery saver on firmware that offers no "low-power" profile) instead of reporting battery saver as not measured.
  - calibrate.py now reads free memory on macOS from vm_stat, so the settings are capped by free memory there as they are on Linux and Windows.
  - The build copy used for the check now keeps the executable bits of the source files, so checks such as ./run_tests.sh or ./gradlew no longer fail with Permission denied on Linux and macOS.
  - The local check now inherits LC_ALL and LC_CTYPE as well as LANG, so it runs in the user's locale when the shell sets the locale only through those variables.
  - run_chain.py no longer fails at its first write on Python 3.9 (the python3 shipped with macOS), because it stopped passing newline= to Path.write_text.
  - With --contract, a cited file name with accented characters no longer draws a false "the packet does not name" warning when the packet and the answer use different Unicode forms (composed and decomposed) of the same name.
  - --packets-dir no longer sends macOS AppleDouble companion files (._NAME) or .DS_Store to agents as packets.
  - An --out-dir typed in a different case or Unicode form than the folder on disk (macOS) no longer causes that folder's earlier answers to be sent again as packets.
  - run_one now returns a failed row with a readable "cannot run claude" error, instead of raising, when the claude process cannot be started.
  - run_oneshot.py now writes answers and recovered contract files on Python 3.9, where Path.write_text has no newline argument and a paid answer was lost to a TypeError.
  - When the claude CLI is not found, run_oneshot now explains that a shell alias or function does not count and that cron, launchd and GUI apps start with a shorter PATH, and says to add claude's folder to PATH; the exit code is still 5.
  - Packets whose names differ only by Unicode composed or decomposed form now get separate answer files, so one answer no longer overwrites the other on macOS.
  - Skill discovery no longer starts a separate claude for a worker folder whose .claude tree differs from its siblings only by Finder's .DS_Store files.
  - Skill discovery no longer treats a file such as .claude/Settings.json as the settings file on a case-sensitive file system, so folders that hold one can again share a single skill-list read.
  - run_tool_worker.py now warns on stderr when the --key-file name is found in none of the folders (for example a wrong-case name on Linux or macOS), instead of silently treating every folder as its own key.
  - A worker whose output contains U+2028, U+2029 or U+0085 inside a JSON string is no longer reported as missing_result, because the stream is now split on newlines only.
  - When a `--skill` folder holds `skill.md` or another wrongly cased name on a case-sensitive file system, the refusal now names the file found and says it must be named exactly SKILL.md.
  - `run_tool_worker.py` refuses two `--skill` folders whose names differ only by case or Unicode form on Windows and macOS, where they are one folder. Linux keeps them apart.
  - When `claude` is not found on PATH, run_tool_worker.py now explains that a shell alias or function does not count and names the usual install folders to add to PATH (exit code 5 unchanged).
  - The drafted function-form check now runs only when executed as the main script, so code that uses multiprocessing with the spawn start method (macOS, Windows) no longer reruns the check in every worker and hangs or fails.
  - A check given as a path to a symlinked executable, such as a venv's .venv/bin/python on Linux or macOS, is now launched through that path instead of the link's target, so the venv's packages are found.
  - When a job's check names python, python.exe or py and only python3 is on PATH, the "check executable not found" error now says to use python3.
  - The job loader now rejects an output directory that lies inside root under a different spelling, such as another letter case on a case-insensitive macOS volume.
  - A job whose file list names the same file in composed and decomposed Unicode spellings is now refused as not distinct, instead of sending that file twice on macOS.
  - Challenge and adjudication evidence that cites an accented file name in a different Unicode normalisation form from the job's file list is now accepted instead of being rejected as incomplete.
  - --reuse now ignores macOS AppleDouble companion files (._*.md) in an earlier run's packets folder, so finished stages on exFAT, FAT or SMB volumes are reused instead of being reported as not finished.
  - A run stopped by SIGTERM or SIGHUP now kills its launcher and records or reserves the interrupted batch's spend, exiting 130 as Ctrl-C does, instead of dying with nothing accounted.
  - A job that lists a file with different letter case from the name on disk is now rejected at plan time on case-insensitive volumes, as it already was on Linux.
  - The check-draft summary now suggests python3 in its example check command when python is not on PATH but python3 is, as on stock Ubuntu and macOS.
  - The plugin description no longer calls workers "isolated". A working copy alone does not isolate generated code from secrets, files or the network.
  - SKILL.md description now says the skill launches paid model runs, adds the words users say (subagents, parallel reviewers, second opinion from another model, delegated worker), and tells the agent to skip it for an ordinary code change it can make and test itself.
  - SKILL.md: the Choose list now says to use `workflow.py`, not `run_tool_worker.py`, to patch known text files.
  - SKILL.md says the `run_oneshot.py` size limits count bytes, not tokens, and gives the packet size in MB that reaches 800,000 tokens for notes, logs and numbered code.
  - `chains.md` now says to use `python3` on macOS as well as Linux.
  - `chains.md` now says to check that `bridge.py` comes from a trusted source before running it, and says so before the first bridge command.
  - `commands.md` now uses one name, "probe", for the paid first call. It also says that `calibrate.py --no-probe` skips a free timing test, not the paid probe.
  - The synthesis check command in `references/synthesis.md` now quotes its two file paths, and the page says to use `python3` if `python` is not found.
  - `wide-waves.md` now says to use `python3` on macOS as well as Linux.
  - `workflows.md` now says that `witness_check` exit codes are the reverse of `check`: exit 0 is a reproduced mismatch and exit 1 is a verified match. It also warns that an uncaught Python error exits 1.
  - The usage examples in bridge_batch.py's help now pass "LANE/index" as INDEX and say it is the lane's index folder holding LIVE.json, kept outside the project, instead of the misleading `.prefetch/live`.
  - bridge_batch.py now reports a holder answer of an unexpected shape as a REFUSED part for that request instead of aborting the whole batch with a traceback.
  - The post-pack file check no longer reports "file changed" for untouched files when the project or output directory is given as a relative path or lies under a symlink or mapped drive.
  - A failed Prefetch step now reports Prefetch's exit code and the full path of prefetch.log instead of a fixed message.
  - A project reached through a linked or relative root folder (such as /tmp on macOS) is no longer wrongly rejected with "file changed" when its files are byte-for-byte unchanged.
  - Error messages for unreadable or invalid input files are no longer wrapped in an extra pair of quotes with their backslashes escaped a second time, so Windows paths in them are readable again; messages longer than 600 characters are now truncated.
  - A line of the brief that ends with an Arabic or Greek question mark, or with `??` or `?!`, now counts as a guess (a line nobody has confirmed), like a line that ends with `?`.
  - The free check on the untouched files stops the run when bash, dash or zsh could not find a command, as it already did for `cmd.exe`. No writer is paid for a check that never started.

  </details>

## 2.6.0

- New `workflow.py brief JOB.json` drafts a targeted brief in one capped call for the user to correct, and the new job key `brief_file` shows the confirmed brief beside the request in every prompt. Optional `brief_model` picks the drafting model.
- New `workflow.py check JOB.json` drafts an acceptance check from the confirmed brief in one capped call, for the user to read before using it. The draft is never executed. Optional `check_model` picks the drafting model.
- `workflow.py check` asks for one function `check(m)` and supplies the loader itself when every job file is a `.py` file with its own module name. `CHECK.draft.py` stays one standalone script. Other jobs keep the whole-script prompt, and the new job key `check_form` (`"function"` or `"script"`) forces a form.
- New `gated` workflow recipe: the check runs first on the untouched files, at no model cost. Then the first model in your list (the model ladder) writes a patch, and the next, stronger model is paid for only after a failed check. No review stage. The check log goes to a repair only with `"share_check_output": true`. A check that cannot start stops the run before any paid call.
- One-shot `--contract`: an answer with exactly one valid JSON object inside prose stays `ok: false`, gains `contract.recoverable` and a `NAME.recovered.json` beside it. `--accept-embedded-json` accepts it with a warning. Nothing is repaired silently.
- Doer rows gain `answer_form` (`whole`, `fence`, `embedded` or `null`). `--json-answer` adds the parsed object as `answer`, with `answer_recovered` and `answer_note`. `ok` never changes.
- A usage-limit stop is read only from stderr, an error result or an assistant API-error event. A `429` in a model's own text, in raw stream output or in a retry notice no longer stops a batch.
- After a limit stop every packet that never started gets a row. A timed-out doer keeps its partial output and replaces an older `result.json`.
- `run_chain.py` stops before paying reviewers and deciders when no writer produced an edit.
- A `run_chain.py` run in which any agent failed exits 6 instead of 0, and the packets and the summary name each failed agent. **Behaviour change: callers that treat only exit 0 as success will see these runs as failures.**
- The stagger test reads the launcher's own start times, so machine load cannot fail it.
- Every worker's environment holds `BARE_AGENTS_WORKER=1`, so a guard hook written for the user's own chat can let workers through.
- With `--skill`, the launcher first asks Claude Code for each folder's skill list (skill discovery). Folders that share a parent and have byte-for-byte the same `.claude` content now share one such request instead of one each. Every other folder still gets its own.
- `commands.md` and the full guide now give the same `needs_context` advice: one retry by a fresh agent with the original packet plus the missing material.
- SKILL.md gives the measured route for a vague change: a brief the user has corrected, a check drafted by Opus or Sonnet (`check_model`; Haiku could not) for the user to read, then `gated` with a model ladder. Measured on 24 jobs run twice with a simulated user, with `stop_if_baseline_passes` and `share_check_output` set to `true` (both default to `false`): 47 of 48 correct, one stopped, no wrong patch delivered. Nobody read the drafted checks in any measured run. With the draft brief left unread, 48 runs gave 14 correct patches, 30 wrong patches and 4 that stopped without one.
- `workflow.py plan` and `run` take an opt-in `--reuse PRIOR_OUTPUT`. A rerun into a fresh `output` keeps every finished stage whose inputs are identical (file bytes, request, brief, recipe, model, effort, prompt text and earlier evidence) and pays only for the rest. Reused stages are marked in `result.json` and `SUMMARY.md` and left out of the new cost. If reuse the plan relied on fails at run time, the run stops with exit 4 before paying for that stage.
- In `review` and `adversarial`, a reader verdict of unchanged now runs the check once on the untouched files at no model cost. If it passes, no writer is called and the verdict goes to the reviewer as candidate `reader`. If it fails, the writer runs and is told what the check found. If it cannot start, the run ends with exit 4 before any writer is paid. The reader's brief reaches every reviewer, and `"stages": {"read": false}` drops the reader in `review`. **Behaviour change:** `selected` can now be `reader`.
- On Windows (tested), every `claude` start, the load-check probe included, is stopped as a whole process tree on `--timeout` or Ctrl+C, also behind an npm `claude.cmd` shim. A 5 second timeout used to wait 40 seconds for the agent.
- **Not yet run on Linux or macOS:** the timeout, Ctrl+C and `nohup` cases. The code is written to stop the whole process tree there too. It leaves a signal that is already ignored as ignored, so a batch under `nohup` should outlive its terminal.
- **Behaviour changes:** a probe that times out on a usage limit now exits 11 (a usage limit stopped the run), not 12 (the load check failed). The doer's probe now gets the `--timeout` limit, at most 300 seconds. Before, it always got 300 seconds, so a shorter `--timeout` did not stop it sooner.
- `workflow.py brief` accepts a job without `check`, as `workflow.py check` does. `plan` and `run` still require it.
- `workflow.py check` treats an `UNDECIDED:` first line as undecided in any letter case, also behind `#`, `*`, backticks or spaces. Before, such a reply was saved as a check that could pass everything.
- Shared skill discovery recognises `.claude/settings.json` and `settings.local.json` in any letter case, so folders whose settings hold more than `skillOverrides` are never grouped.
- `workflow.py check`, `plan` and `run` exit 2 before any model call when a line of `brief_file` ends with a question mark. The mark means the line is a guess. **Behaviour change: a confirmed brief that keeps such a line is now refused.** Confirm or correct the line, then remove the mark. To run with the marks left in, set the new job key `allow_unconfirmed_brief` to `true`. The plan and `result.json` then record `unconfirmed_brief_lines`. `workflow.py brief` says how many lines end with a question mark.
- Fixed 60 faults, listed below. All 60 are code fixes, and each has a test that failed before the fix.

  <details><summary>The 60 fixes</summary>

  - A worker failure is no longer reported as a usage limit just because the digits 429 appear inside a longer number or an id.
  - A repeated stop signal or Ctrl+C while a launcher is stopping its workers no longer leaves some of them running.
  - The load-check probe now returns its documented error result, instead of a traceback, when the worker command cannot be started or its working folder does not exist.
  - The load check now reports a failed probe, including any rate limit, when the worker's reply is not a result with a readable token count, instead of recording a start load of 0 or crashing.
  - When bridge_batch.py runs the bridge as a separate process and it fails with nothing on standard output, the message now gives the reason from standard error instead of being empty.
  - bridge_batch.py no longer crashes at startup when Python runs with -OO or PYTHONOPTIMIZE=2.
  - On Linux, calibrate.py no longer says a machine without a battery is running on battery when its only listed power supplies are idle USB or wireless ports.
  - The calibrate.py probe now uses at most 60 worker processes on Windows, so it no longer fails or hangs on machines with more than about 60 logical processors.
  - calibrate.py now scales its settings to the processors and memory that CPU affinity and control group limits allow the process, and skips the timed probe for --volume when battery saver is on.
  - calibrate.py now names each of free memory, mains or battery, and battery saver that it could not measure, instead of saying so only when all three were missing.
  - A candidate file that the check command deletes or replaces with a directory is now reported as "file changed" instead of raising a raw operating system error.
  - A model reply whose edit has a non-string file name is now always rejected with the usual "edit outside editable paths" error instead of a possible TypeError.
  - Generated patches now stay applicable when a changed file contains a form feed, lone carriage return, U+2028 or another non-LF line separator.
  - Local checks now receive the variables that locate the user's home, profile and cache folders, so tools such as go and npm can run, while credential variables are still withheld.
  - run_chain.py no longer writes stray code fences into a file when an agent wraps both the before and after text of an edit in fences; an edit whose fences are unclear is thrown out with a reason.
  - run_chain.py now imports a bridge in its own process only when the bridge's top level does no work beyond imports and definitions, and a bridge that exits while loading falls back to one process a pick instead of ending the chain.
  - run_chain.py now accepts a pick or edit whose path matches a file exactly even when a longer path ends the same way, and no longer applies one addressed to a different directory to a file that only shares its name.
  - Glob entries in a run_chain.py config now skip hidden files and __pycache__, as folder entries do, unless the pattern names them explicitly.
  - run_chain.py now refuses an input file that is not UTF-8 text when it loads the config, naming the file and leaving earlier results in place.
  - A second `run_chain.py run` on an output folder that another run is still using now refuses to start (exit 2) instead of moving the live run's files and spending twice.
  - A reader's pick that gives its line as a range or with extra numbers, such as `12-14`, is now checked at the first number instead of at all the digits joined together.
  - A bridge error on one pick no longer aborts the run when the bridge is imported in-process; that pick is treated as not confirmed, as it already was with one process a pick.
  - run_chain.py now drops an edit block that has no `=== END` of its own, with a reason, instead of merging the next block into its replacement text.
  - Edits whose text a model wrapped in code fences no longer write those fences into the file, and blank lines are kept when copied line-number prefixes are removed.
  - File text quoted inside a writer's edit block is no longer taken for a note or a verdict, and each verdict is counted once, by its own REAL or NOT field.
  - Resuming run_chain.py from a later stage now still exits 6 and reports the failed agents when a reader, writer or reviewer from a reused stage had failed.
  - Running `apply` again now leaves edits it already made alone and reports them as already applied, keeps earlier reports in APPLY.md, preserves the line endings of untouched lines, and replaces each file atomically.
  - run_chain.py no longer crashes at startup when Python runs with -OO or PYTHONOPTIMIZE=2, which strip the docstring its help text is built from.
  - run_oneshot.py now records a warning that says why when an answer is rejected because it holds an integer too long for Python to convert.
  - With --contract, a cited file now has to match a whole path in the packet to avoid the "does not name" warning, and a blank rationale is an error even when the edit cites a file outside the packet.
  - One-shot answers containing the characters U+0085, U+2028 or U+2029 are no longer lost, and their cost is recorded.
  - Rerunning run_oneshot.py on a packets folder no longer sends earlier answers from its output folder as paid packets, and an invalid --glob now gives a usage error instead of a traceback.
  - run_oneshot.py now refuses a packet saved as UTF-16 (as Windows PowerShell 5.1 redirection writes it) before anything is spent, instead of sending garbled text to the agent.
  - run_oneshot.py now clears a packet's earlier answer and recovered files before handling it, and a failed write of either file gives a failed row that keeps the real cost and token counts.
  - A one-shot agent that ends normally without any answer text is now reported as "empty answer" instead of "success" or blank space.
  - run_oneshot.py now records a reply written by the CLI itself (model `<synthetic>`), such as an API error message, as a failed row instead of counting it as an answer.
  - With --packets-dir and a recursive --glob, run_oneshot.py no longer sends answers, recovered objects or logs from earlier runs as new packets, even when a new packet changes the default output folder.
  - An unexpected error in one packet, or a failed write to results.jsonl, no longer cancels the rest of a run_oneshot batch: that packet is counted as failed, the other packets still run, and the summary is printed.
  - Tool workers now keep the user's PreToolUse guard hooks when settings.json starts with a UTF-8 BOM, and a warning is printed when that file exists but its hooks cannot be read.
  - Grouping folders by skill set now hashes large .claude trees in blocks and side by side, within --jobs and at most 4 at a time, and still stops promptly on Ctrl+C.
  - Running again in the same folder with a different --skill now switches the named skill back on if an earlier run had switched it off in .claude/settings.json.
  - A very large whole number for per_key in the --control file no longer crashes a running wave, and whole numbers in control change messages are now always shown in full.
  - A tool worker that times out now always gets its timed_out row, even when its last text holds a broken emoji or its folder is gone, instead of stopping the whole wave.
  - run_tool_worker.py now rejects different --skill folders that share a name instead of silently mixing their files into one skill.
  - A skill that cannot be copied into a working folder now stops the launch with a clear "no worker started" message and exit code 5 instead of a traceback.
  - With skills on and several folders, the load check message now names the one folder it measured and says the others were not checked.
  - `run_tool_worker.py` now opens the `--out` file before copying skills or making any paid call, and exits with code 4 and a clear message if it cannot be opened.
  - The tool worker launcher now stops with an error instead of hanging when it cannot record a finished worker's row, for example because the disk is full or stderr is closed.
  - A worker whose result files cannot be written now gets an error row with its report kept, and half an emoji in a report no longer raises an error, so neither stops the other workers in the wave.
  - The tool worker scheduler no longer wakes about 200 times a second while workers run with no stagger pending; it now waits up to 0.1 seconds or until a worker starts or finishes.
  - A check that runs and fails is no longer reported as unable to run just because its output quotes a "can't open file" or "is not recognized" message.
  - A brief_file that is not UTF-8 text is now rejected with a message that names brief_file instead of a raw codec error.
  - A check given as a bare command name is now found only through PATH and stored as an absolute path, so a same-named file in the current directory can no longer replace it on Windows.
  - Workflow receipts now keep a valid reported charge when another field in the same row holds NaN or infinity.
  - Bare URLs, www. addresses, email addresses, @names and #123 references in model replies no longer become active links in SUMMARY.md.
  - Workflow runs now check the size of every prompt in a stage before launching any of its batches, so an oversized prompt no longer wastes an earlier paid batch.
  - A contest candidate whose check times out is now excluded, and the other paid proposals are still checked and reviewed.
  - The brief command now warns about a missing heading even when an ordinary line or bullet starts with the same word.
  - A selected proposal that changes nothing is now reported as unchanged with no patch, instead of as a fix that links to files that were never written.
  - Pressing Ctrl-C during a workflow run now writes result.json and SUMMARY.md with the reported and reserved cost, including the interrupted batch, and exits with code 130.

  </details>

## 2.5.2

- Requested skills are discovered in up to four folders at a time. All lists are validated before overrides are written, and child processes are stopped on exit.
- One-shot contracts reject ambiguous JSON. Partial or duplicated billing records are accounted for before any further stage.
- The examples are paired with Prefetch 1.9.2.

## 2.5.1

Use `datasets-frontier-bare-agents` for the plugin and its skill. Repository links, examples and checks now use the Datasets Frontier names. Existing Python file names and job fields still work.

The example `prepare.py` finds Prefetch's `job_packet.py` in a sibling clone or in a matching installed pair, 2.5.1 beside Prefetch 1.9.1. Pass `--prefetch` for any other layout. `workflow.py` reads the path from the job and does not search.

## 2.5.0

First release in [Datasets-Frontier-Bare-Agents](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents). The public predecessor ended at [2.2.0](https://github.com/Achillesfeel/bare-agents/tree/7d3690236fd6533ea835436cd4140c09f5295e2f). The MIT licence and command names carry over.

- A batch can be planned before spending, including its load check. Missing receipts are tracked and an empty chain stage is stopped.
- The quick, review, adversarial and contest workflows run on Prefetch snapshots. A selected proposal is rechecked before the patch is written.
- Claims are reviewed against structured evidence. Refused worker calls are detected, and parent memory files are left out when task skills are loaded.
- Windows CLI shims and Linux resource signals are supported. Two worked examples and eight matched review fixtures are added.

## Earlier public releases

The following entries are historical. Follow the current skill for commands and spending approval.

## 2.2.0 (5 December 2026)

- **A chain confirms its picks in one process.** `run_chain.py` loads the prefetch bridge once and asks every pick there. Before, it started one process a pick. A bridge that cannot be loaded safely still runs the old way.
- **New: bridge_batch.py.** A doer writes its checks into one JSON list and asks them all in one run. Measured once in a chain of doers: a judge's turns fell from 97 to 33 and the run from 502 s to 281 s.
- The skill page says what a doer's report must hold (status, files changed, each check with its last line, decisions, what is left) and when a doer stops with `BLOCKED`.
- `run_oneshot.py` refuses a packet above 2.4 MB (was 2.6): 1,000,000 tokens at 2.4 bytes a token.
- 150 offline tests. One wave test no longer depends on which of two threads starts first.

## 2.1.0 (5 December 2026)

- **New: run_chain.py** runs a chain of one-shots (readers, a script check, a decider), with a reference page and a worked example.
- Prefetch is step 1 of "Run it". The skill starts itself up to 5 dollars a run; above that it needs the owner's typed command.
- Dollar amounts are written in words: a dollar sign before a digit was swapped for a stray word when the page loaded with arguments.

## 2.0.0 (4 December 2026)

Back to basics: two kinds of agent, half the code.

- **Breaking:** `run_worker.py` is gone. A reader is now a one-shot with `--contract`: `run_oneshot.py` checks the answer against the reader's JSON shape, field types included.
- **Breaking:** the Trailmark slicer (`build_slice_packet.py`) and `chunk_packets.py` are gone; build packets with the prefetch plugin's `folder_packet.py` or `meaning_packet.py`, sized in bytes. Cut flags: `--only-skills`, `--system`, `--max-overhead-tokens`, `--max-input-tokens`; stagger is a control-file key only.
- **One launcher core** (`bare.py`): the environment filter that keeps secrets out of agents now lives in one place.
- **Fixed:** the doer's prompt went on the command line, so a long task failed on Windows and one starting with "-" read as a flag (now on stdin); one-shot answer files could overwrite each other; calibrate could suggest a width the launchers refuse; a non-object stream line or a missing `claude` crashed a launch.
- 5,149 → 2,590 Python lines; 122 offline tests. On five real jobs, three trials each, it matched 1.5.3 at 15 of 15 and cost 7% less.

## 1.5.3 (4 December 2026)

- **How many at once, from 9,010 recorded runs.** `calibrate.py` now gives two sets: agents that run things (5, 10 and 16 on a 16-processor laptop) and agents that only read (6, 16 and 20). `--kind no-tools` picks the second. A shell call took 10 seconds with one or two agents running, 22 with eleven to twenty and 48 above twenty; above twenty side by side, one start in forty got no answer.
- **`run_oneshot.py`:** the default time limit is 900 seconds, down from 1,800: no recorded good answer took longer, and a hung agent no longer holds its slot for half an hour. A packet that cannot fit is not sent, one that may not fit gets a warning, and a refusal for length says to split the packet.
- **Effort:** a Haiku one-shot that only extracts or lists should run at low effort. On the same eight packs it took 30% less time and cost 60% less, with 97% of its quotes on the line it named against 98% at medium.
- `references/commands.md` has a table of time limits by kind and model.
- 162 offline tests.

## 1.5.1 (4 December 2026)

- The plugin now shows as "Datasets Frontier Bare Agents", with a shorter description that claude.ai accepts (its limit is 500 characters).
- No script or skill text changed.

## 1.5.0 (4 December 2026)

- SKILL.md: **how much one agent can read** (packs sized in tokens; Haiku found 99 of 100 planted markers in packs up to 2.3 MB), **checking a finding exactly** through the prefetch bridge, and the **chain**: Haiku reads, a script confirms every pick, Sonnet judges what was confirmed, Opus builds.
- Agents that must check things should have a shell: asking through request files cost two tool calls a question.
- No script changed.

## 1.4.0 (4 December 2026)

- **`scripts/calibrate.py`** reads the machine (logical processors, free memory, mains or battery), runs a six-second probe, and prints low, middle and upper settings for how many agents to run at once. They are scaled from one measured laptop, capped by free memory, and lowered when the probe shows throttling or battery saver is on.
- **A detached orchestrator.** SKILL.md and `references/commands.md` describe one doer that holds only the prefetch skill: it builds the packets, fires its own no-tools branches, and sends a wider packet to any that answer "not in packet".
- SKILL.md now lists the good options only, and says who finds and who fixes: a strong model hunts and proves, a cheap model fixes at volume, and a script judges both.
- 158 offline tests.

## 1.3.0 (4 December 2026)

- **One-shot agents.** `scripts/run_oneshot.py` runs agents with no tools that get your steps and one packet and answer once in plain text. They start at about 660 tokens. An answer that runs past the output limit comes back in pieces; the launcher joins them.
- **The doer launcher stops a worker's whole process tree** when its timeout passes, when it ends and when the launcher is interrupted. Before, a timed-out agent's scripts could keep running.
- **Wide waves.** `--key-file` and `--per-key` cap how many agents share one project, `--stagger` spaces their starts, `--control FILE` widens, narrows or pauses a running wave, and `--jobs` goes up to 16.
- Agents get only named `CLAUDE_*` variables from the session, and `--pulse-seconds` is bounded.
- SKILL.md is rewritten around the three kinds of agent and one table: what each job is for, the best-value setup, and what to warn about. The Playbook and its update step are removed. The agent roster and the wide-wave notes moved to `references/`.
- 149 offline tests.

## 1.1.0 (30 November 2026)

- The skill can start on its own. It used to run only when you typed `/bare-agents`. Now Claude can pick it when a job fits, but it asks first: how many agents, which model, how many at once and the spending cap, with a "light version" on a small sample as a second choice. Type `/bare-agents` to skip that question.
- The plan always comes before the spend. Even when you type the command, Claude shows the plan with the cap per agent and in all, and waits for a yes.
- A usage limit stops the run. Once a reader meets a usage or rate limit, no new reader starts; before, the rest kept starting and failing. Both launchers now exit 11 on a limit, even when it hit the last agent.
- A limit the probe agent meets is reported as a limit (exit 11), with its message, not as a failed load check (exit 12).
- A doer run with a prompt file it cannot read stops with a clear message and exit 4, not a Python traceback.
- `chunk_packets.py --out packets/a.json` creates `packets/` if it is missing, so the documented first step no longer crashes.
- `references/commands.md` lists every exit code (4 and 5 added) and the load limit for each kind of agent.
- SKILL.md: three more confirmed runs in the Playbook, notes on what sonnet and fable are good for, and a "Where it runs" note for cloud sessions, where the launcher should start under a trimmed environment.
- New tests: `test_launcher_parity.py`, plus new cases in `test_chunk_packets.py` and `test_run_worker.py`. The reader tests no longer need Claude Code installed. `python3 -m pytest` in `scripts/` now runs all seven test files.

## 1.0.2 (29 November 2026)

- Doers carry your guards. The doer launcher reads the PreToolUse hooks in `~/.claude/settings.json` and passes them to every agent with `--settings`, so a bare agent is held to the same rules as the session that started it. It prints how many it passed.
- `--skill <folder>` gives a doer one or two named skills and switches every other skill off, so it lists only what you gave it. `--only-skills a,b` does the same for skills already in the folders.
- The load limit is 15,000 tokens for doers with skills on (12,000 without). `--max-overhead-tokens` changes it for one run.
- Agents get a filtered environment. `--pass-env NAME` lets one more variable through.
- Text encoding fixes in both launchers, so reports with non-ASCII characters no longer break a run on Windows.
- SKILL.md: a skilled-agents section (the tools each kind of agent needs, sixteen agent recipes), a note that guards go with every doer, and a note on pacing agents against your plan's usage limits.
- New tests: `test_guards.py` and `test_launcher_fixes.py`.

## 1.0.1 (28 November 2026)

- The skill's description no longer mentions its old name.
- Playbook: two more confirmed runs. 30 workers fixed prefetch's 22 known faults, and two opus doers fixed the script bugs that live testing found in ten design skills.
- This marketplace also lists prefetch, so the pair installs from one place.
- Author and copyright holder: Datasets Frontier.

## 1.0.0 (28 November 2026)

- First public release.
