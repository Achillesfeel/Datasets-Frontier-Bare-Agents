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

5. **Apply only with separate approval**, to a copy first: `run_chain.py apply`, as [chains](chains.md#start-with-one-file) shows.

6. **Refresh what the lane knows.** After any edit to the source, from the Prefetch skill folder:

   ```sh
   python -I -B scripts/lane.py changed "JOB/lane"
   ```

7. **Next cycle.** Change `output` in `chain.json` to a new folder and go back to step 2. Do not edit the source while readers run: the bridge reads the file on disk now.

8. **Close the lane** when the last cycle's checks are done: `python -I -B scripts/lane.py close "JOB/lane"`. Continue only when `state` is `closed`.

## Size it

A cycle starts `lenses × slices` readers, `slices` writers, `lenses × workflows` reviewers and `workflows` deciders. Three workflows of five slices with two lenses is 30 + 15 + 6 + 3 = 54 agents. Ten such cycles give 540 answers. The conductor reads seven files a cycle: one summary, then a report and an edit list for each workflow.

Add every cycle's `dry` ceiling before you ask for a total. One measured chain of this shape cost US$4.92 and took about six minutes. Agents mostly spend far less than their budgets, and that one run is not a price for the next.

## Rehearse it without a model

`examples/loop/stand_in.py` answers each tier in the chain's own formats from the packet alone. It proves the plumbing: packets, receipts, the lane's confirmations, the edit checks and `final/`. It says nothing about what a model would find.

```sh
python -I -B scripts/run_chain.py run "JOB/chain.json" --launcher examples/loop/stand_in.py --launcher-overhead-usd 0 --live-index "JOB/lane/index" --bridge "BRIDGE" --cap-usd 1
```

Rehearsed once, on 31 December 2026, on one Windows laptop: ten cycles of 54 stand-in agents over 15 guide files gave 540 answers. All 300 reader picks were confirmed through a live lane. Each cycle took about one second outside model time, and the lane opened in about five. So the wait in a real run is the models, not the harness.

**Not yet run:** this loop with live models at this size. Until it is, treat the cycle count, the cost and the quality of what comes back as unknown.
