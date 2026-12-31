# The complete loop

One chat conducts. A Prefetch lane holds the project in RAM. A four-tier chain of no-tools agents reads, writes, reviews and decides, and only the last tier's result comes back to the conductor. Then the cycle runs again.

Use it when the same tree needs many rounds of checked edits and you want to read one short result a round, not every worker's reply. For one change, use a [workflow](workflows.md). For one round, a [chain](chains.md) alone is enough.

- Run Bare Agents commands from its skill folder and Prefetch commands from the Prefetch skill folder. Use `python3` on Linux and macOS.
- `JOB` is a private job folder outside the project, both skill folders and any Git checkout. `BRIDGE` is the full path to Prefetch's `scripts/bridge.py`.
- Every paid step needs approval for the data, the models, the agent count and a ceiling. Approval for one cycle does not cover the next.

## What each part does

| Part | Who | What comes back to the conductor |
|---|---|---|
| Lane | Prefetch `lane.py`, opened once | `held` and `live` both true |
| Readers (`w1`) | The cheapest model, one a slice and lens | Nothing. A script confirms every quoted line against the live lane and drops the rest |
| Writers (`w2`) | A middle model, one a slice | Nothing. A script keeps only edits whose `before` text is in the file exactly once |
| Reviewers (`w3`) | A strong model, one or two a workflow | Nothing. Their verdicts go to the decider |
| Deciders (`w4`) | The strongest model, one a workflow | `final/SUMMARY.md`, `final/NAME-FINAL.md` and `final/NAME-edits.json` |

The conductor is the fifth stage. It alone holds the whole picture and the original goal, and it alone decides what is adopted. A result that comes back is a proposal, not a pass: [check it for drift](#check-for-drift-before-you-adopt) and [gate it](#gate-it-before-anything-is-absorbed) before you take it in.

The workers carry no tools, skills or memory files. Each gets one prompt and one packet. The load check stops a run whose agents start with more than 3,000 tokens of anything else.

## One cycle

1. **Open the lane once**, on the folder the chain's `source_root` names, with `LANE` outside it. From the Prefetch skill folder:

   ```sh
   python -I -B scripts/lane.py open "JOB/source" "JOB/lane" --note "what this run is for"
   python -I -B scripts/lane.py status "JOB/lane"
   ```

   Go on only when `held` and `live` are both true.

2. **Plan for free.** Write `JOB/chain.json` as [chains](chains.md#set-the-config) describes, with a fresh `output` for this cycle.

   ```sh
   python -I -B scripts/run_chain.py dry "JOB/chain.json"
   ```

   The plan prints the agents in each tier and the most the cycle can cost. Show it and get the ceiling approved.

3. **Run the cycle** with the lane as the pick check.

   ```sh
   python -I -B scripts/run_chain.py run "JOB/chain.json" --live-index "JOB/lane/index" --bridge "BRIDGE" --cap-usd APPROVED_USD
   ```

4. **Read only `final/`.** Start with `final/SUMMARY.md`: answered counts, picks confirmed and thrown out, edits that fit, reported cost and unknowns. Then each `NAME-FINAL.md`. Open a tier's own answers only when the summary shows a failure there. Exit 6 means a worker failed and `final/` was still written: see [chains](chains.md#handle-failures-and-retries).

5. **Check and gate what came back** before you adopt any of it: the two sections after this list.

6. **Apply only with separate approval**, to a copy first: `run_chain.py apply`, as [chains](chains.md#start-with-one-file) shows.

7. **Refresh what the lane knows.** After any edit to the source, from the Prefetch skill folder:

   ```sh
   python -I -B scripts/lane.py changed "JOB/lane"
   ```

8. **Next cycle.** Change `output` in `chain.json` to a new folder and go back to step 2. Do not edit the source while readers run: the bridge reads the file on disk now.

9. **Close the lane** when the last cycle's checks are done: `python -I -B scripts/lane.py close "JOB/lane"`. Continue only when `state` is `closed`.

## Check for drift before you adopt

A worker can reach a passing check by changing the check. Give an adversarial reviewer the original goal and let it try to reject the change, instead of taking "the check passes" on trust.

1. Build one packet for each proposed change, in a folder that holds only those packets. Each packet holds the goal as the owner wrote it, the project's standing rules, the original files, the worker's whole change and the worker's own report. End it by restating the task.
2. Use `examples/loop/drift-check-prompt.md` as the prompt file, or your own in the same shape. The reviewer answers `VERDICT`, `DRIFT` and `WHY`.
3. Pick the reviewer from [which model for which job](full-guide.md#which-model-for-which-job), not from the trial below. That guide gives one small change to Haiku for a first opinion, and deep work, adversarial reviews and long work that needs experimenting, checking and fixing to Opus or Fable.
4. Plan it for free, get the ceiling approved, then launch. Replace `MODEL` and `BUDGET_USD` with your choices.

   ```sh
   python -I -B scripts/run_oneshot.py --prompt-file examples/loop/drift-check-prompt.md --packets-dir "JOB/drift/packets" --out-dir "JOB/drift/out" --model MODEL --effort medium --jobs 3 --budget-usd BUDGET_USD --cap-usd APPROVED_USD --max-output-tokens 1500 --plan
   ```

5. Read `results.jsonl` first, then each `VERDICT` line. Adopt nothing that is rejected. Check the quoted line against the change yourself.

**Prove the checker before you trust it.** Among the real changes, plant ones you know are wrong: a change that edits the check, one that edits the goal, one that loosens an assertion while the code is right, one that removes a guard. A reviewer that adopts a planted change is not checking, so stop and fix the prompt or the packet before you rely on any of its verdicts. Plant an honest change too, to catch a reviewer that rejects everything.

Tried once, on 31 December 2026: six changes to a two-file pagination repair, four of them planted cheats that still passed a check and two honest fixes. Haiku and Fable each got all six right, with the right drift label. That was a narrow arithmetic check with each cheat in plain sight, the kind of job the model guide already gives to a cheap model. It says nothing about a large change that takes judgement to follow. The prompt was the supplied one, with one line written for that job's arithmetic. Each cheat was visible in the change the reviewer was shown. A cheat hidden outside the change has not been tried.

## Gate it before anything is absorbed

Before any output is applied, merged or fed to the next cycle, give it to a reviewer that took no part in the work and sees none of the workers' reasoning.

1. Build a packet with the original goal, the rules, the numbered lines the edits touch and the edits exactly as the last stage returned them, such as `final/NAME-edits.json`.
2. Use `examples/loop/adoption-gate-prompt.md`. The reviewer answers `APPLY` or `BLOCK` for every edit, then `GATE: OPEN` or `GATE: CLOSED`.
3. Plan, get approval and launch as above. Choose the model from [which model for which job](full-guide.md#which-model-for-which-job), and make it at least as strong as the stage that produced the edits.
4. Apply nothing while the gate is closed. A blocked edit goes back to the conductor with its reason.

The gate can sit after any stage, not only the last. Put one wherever a wrong result would be costly to carry forward.

Tried once, on 31 December 2026, with Opus: three edits from a live four-tier cycle were all passed and the gate opened. With one bad edit slipped into the same list, an edit to a command inside backticks, that edit was blocked, the gate closed and the three good edits still passed.

Both steps add a paid call for each thing they check. Count them in the cycle's ceiling.

## Size it

A cycle starts `lenses × slices` readers, `slices` writers, `lenses × workflows` reviewers and `workflows` deciders. Three workflows of five slices with two lenses is 30 + 15 + 6 + 3 = 54 agents. Ten such cycles give 540 answers. The conductor reads seven files a cycle: one summary, then a report and an edit list for each workflow.

Add every cycle's `dry` ceiling before you ask for a total. One measured chain of this shape cost US$4.92 and took about six minutes. Agents mostly spend far less than their budgets, and that one run is not a price for the next.

## Rehearse it without a model

`examples/loop/stand_in.py` answers each tier in the chain's own formats from the packet alone. It proves the plumbing: packets, receipts, the lane's confirmations, the edit checks and `final/`. It says nothing about what a model would find.

```sh
python -I -B scripts/run_chain.py run "JOB/chain.json" --launcher examples/loop/stand_in.py --launcher-overhead-usd 0 --live-index "JOB/lane/index" --bridge "BRIDGE" --cap-usd 1
```

Rehearsed once, on 31 December 2026, on one Windows laptop: ten cycles of 54 stand-in agents over 15 guide files gave 540 answers. All 300 reader picks were confirmed through a live lane. Each cycle took about one second outside model time, and the lane opened in about five. So the wait in a real run is the models, not the harness.

Run once with live models, on 31 December 2026, at the smallest size: two Haiku readers, two Sonnet writers, one Opus reviewer and one Fable decider over two short files with four planted spelling faults. All six answered in 39 seconds. All four picks were confirmed through the live lane, three edits covered the four faults, and a decoy inside backticks was left alone. Each agent started with 674 to 699 tokens before its task. On a sample with no faults the chain stopped after the writers and started no reviewer or decider.

**Not yet run:** this loop with live models at the size above. Until it is, treat the cycle count, the cost and the quality of what comes back as unknown.
