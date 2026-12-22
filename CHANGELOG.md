# Changelog

## 2.6.0

- New `workflow.py brief JOB.json` drafts a targeted brief in one capped call for the user to correct, and the new job key `brief_file` shows the confirmed brief beside the request in every prompt. Optional `brief_model` picks the drafting model.
- New `workflow.py check JOB.json` drafts an acceptance check from the confirmed brief in one capped call, for the user to read before using it. The draft is never executed. Optional `check_model` picks the drafting model.
- `workflow.py check` asks for one function `check(m)` and supplies the loader itself when every job file is a `.py` file with its own module name. `CHECK.draft.py` stays one standalone script. Other jobs keep the whole-script prompt, and the new job key `check_form` (`"function"` or `"script"`) forces a form.
- New `gated` workflow recipe: the check runs free on the untouched files, one writer per rung of a model ladder, and a stronger model is paid for only after a failed check. No review stage. The check log goes to a repair only with `"share_check_output": true`. A check that cannot start stops the run before any paid call.
- One-shot `--contract`: an answer with exactly one valid JSON object inside prose stays `ok: false`, gains `contract.recoverable` and a `NAME.recovered.json` beside it. `--accept-embedded-json` accepts it with a warning. Nothing is repaired silently.
- Doer rows gain `answer_form` (`whole`, `fence`, `embedded` or `null`). `--json-answer` adds the parsed object as `answer`, with `answer_recovered` and `answer_note`. `ok` never changes.
- A usage-limit stop is read only from stderr, an error result or an assistant API-error event. A `429` in a model's own text, in raw stream output or in a retry notice no longer stops a batch.
- After a limit stop every packet that never started gets a row. A timed-out doer keeps its partial output and replaces an older `result.json`.
- `run_chain.py` stops before paying reviewers and deciders when no writer produced an edit. Failed agents are named in the packets and the summary, and such a run exits 6 instead of 0. **Behaviour change: callers that treat only exit 0 as success will see these runs as failures.**
- The stagger test reads the launcher's own start times, so machine load cannot fail it.
- Every worker's environment holds `BARE_AGENTS_WORKER=1`, so a guard hook written for the user's own chat can let workers through.
- With `--skill`, folders with the same parent and byte-for-byte the same `.claude` content share one skill discovery start instead of one each. Any other folder is still read itself.
- `commands.md` and the full guide now give the same `needs_context` advice: one retry by a fresh agent with the original packet plus the missing material.
- SKILL.md gives the measured route for a vague change: a brief the user has corrected, a check drafted by Opus or Sonnet (`check_model`; Haiku could not) for the user to read, then `gated` with a model ladder. Measured on 24 jobs run twice with a simulated user, with `stop_if_baseline_passes` and `share_check_output` set to `true` (both default to `false`): 47 of 48 correct, one stopped, no wrong patch delivered. Nobody read the drafted checks in any measured run. With the draft brief left unread, 48 runs gave 14 correct and 30 wrong patches.
- `workflow.py plan` and `run` take an opt-in `--reuse PRIOR_OUTPUT`. A rerun into a fresh `output` keeps every finished stage whose inputs are identical (file bytes, request, brief, recipe, model, effort, prompt text and earlier evidence) and pays only for the rest. Reused stages are marked in `result.json` and `SUMMARY.md` and left out of the new cost. If reuse the plan relied on fails at run time, the run stops with exit 4 before paying for that stage.
- In `review` and `adversarial`, a reader verdict of unchanged now runs the check once on the untouched files at no model cost. If it passes, no writer is called and the verdict goes to the reviewer as candidate `reader`. If it fails, the writer runs and is told what the check found. If it cannot start, the run ends with exit 4 before any writer is paid. The reader's brief reaches every reviewer, and `"stages": {"read": false}` drops the reader in `review`. **Behaviour change:** `selected` can now be `reader`.
- Every `claude` start, the load-check probe included, is stopped as a whole process tree on `--timeout` or Ctrl+C, also behind an npm `claude.cmd` shim on Windows. A 5 second timeout used to wait 40 seconds for the agent. **Behaviour changes:** a probe that times out on a usage limit exits 11, not 12, and the doer's probe obeys a `--timeout` below 300 seconds. A signal already ignored stays ignored, so a batch under `nohup` outlives its terminal. Tested on Windows. The timeout, Ctrl+C and `nohup` cases have not been run on Linux or macOS yet.
- `workflow.py brief` accepts a job without `check`, as `workflow.py check` does. `plan` and `run` still require it.
- `workflow.py check` treats an `UNDECIDED:` first line as undecided in any case and behind `#`, `*`, backticks or spaces. Such a reply was saved as a check that could pass everything.
- Shared skill discovery recognises `.claude/settings.json` and `settings.local.json` in any letter case, so folders whose settings hold more than `skillOverrides` are never grouped.
- `workflow.py check`, `plan` and `run` exit 2 before any model call when a line of `brief_file` still ends with a question mark. The new job key `allow_unconfirmed_brief` set to `true` goes on and records `unconfirmed_brief_lines` in the plan and `result.json`. **Behaviour change: a confirmed brief that keeps such a line is now refused.** `workflow.py brief` says how many lines are marked.
- A review of every function, one builder and one reviewer for each finding, fixed 60 faults. Each code fix has a test that failed before it.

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

- Discover requested skills in up to four folders at a time. Validate all lists before writing overrides and stop child processes on exit.
- Reject ambiguous JSON in one-shot contracts and account for partial or duplicated billing records before any further stage.
- Pair the examples with Prefetch 1.9.2.

## 2.5.1

Use `datasets-frontier-bare-agents` for the plugin and its skill. Repository links, examples and checks now use the Datasets Frontier names. Existing Python file names and job fields still work.

The example `prepare.py` finds Prefetch's `job_packet.py` in a sibling clone or in a matching installed pair, 2.5.1 beside Prefetch 1.9.1. Pass `--prefetch` for any other layout. `workflow.py` reads the path from the job and does not search.

## 2.5.0

First release in [Datasets-Frontier-Bare-Agents](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents). The public predecessor ended at [2.2.0](https://github.com/Achillesfeel/bare-agents/tree/7d3690236fd6533ea835436cd4140c09f5295e2f). The MIT licence and command names carry over.

- Plan a batch before spending, including its load check. Track missing receipts and stop an empty chain stage.
- Run quick, review, adversarial and contest workflows on Prefetch snapshots. Recheck a selected proposal before writing the patch.
- Review claims against structured evidence. Detect refused worker calls and leave out parent memory files when loading task skills.
- Support Windows CLI shims and Linux resource signals. Add two worked examples and eight matched review fixtures.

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
