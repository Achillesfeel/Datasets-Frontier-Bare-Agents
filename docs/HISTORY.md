# How Bare Agents evolved

The first `build-review` job stopped on a faulty check. Sonnet had proposed a Prefetch fix. Once the team corrected the check, they reused the build and Opus approved it. On 20,000 withheld inputs, both implementations preserved 7,468 previously successful results. The alternative returned code on 3,662 previously empty cases, 306 more than the first fix. The [run report](../skills/datasets-frontier-bare-agents/references/full-guide.md#jobs-that-worked) puts the cost at US$0.26 and the time at 44 seconds.

That run illustrates why Bare Agents separates building, checking and reviewing. A mistake in one step need not waste the work already paid for.

## Before the first public release

The maintainer recalls staging Bash commands so results were ready when an agent needed them. Claude Boost and Codex Boost explored the cost of starting tools and repeating reads. The work may have begun in September. The surviving records establish neither the month nor the order of those experiments.

Today Prefetch prepares evidence. **Bare Agents targets Claude Code.** It distributes work and checks what comes back.

The historical public catalogue lists **27 commits and 33 files** for the predecessor. Its first public commit was `391092f787a1d7ef244f08e660dfb6ba2866668a` on **28 November 2026**. Version 1.0.1 followed that day at `71e919cc`. The archived tip, `7d3690236fd6533ea835436cd4140c09f5295e2f`, records 2.2.0 on **5 December 2026**.

This repository’s Git history starts on **22 December 2026** with [2.5.0](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/commit/be492a7beab02f9a0fd5c7fbefc13a821e26f5da). It preserves the [earlier release notes](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/blob/1b533f36953c6361fe8f38a38d81f4298098a524/CHANGELOG.md#earlier-public-releases). The catalogue identifiers document the earlier versions. Their source trees and run logs are outside this history.

## 1.x to 2.2 · Finding the right size for a worker

The 1.0.1 notes record 30 workers fixing 22 known Prefetch faults. The following release let workers use selected skills and carried the user’s tool guards into each job. Version 1.1 stopped launching new readers after a usage limit. Previously they kept starting and failing.

By 4 December, a reader could answer from one packet without tools. A worker editing a project needed a folder, tools and time to run checks. On one laptop, a shell call took about 10 seconds with one or two workers, 22 seconds with 11 to 20, and 48 seconds above 20. That observation helped shape the [width recommendations](../skills/datasets-frontier-bare-agents/references/commands.md#choose-a-width).

Version 2.0 replaced the separate reader launcher with a one-shot that returned a structured answer. Prefetch took over packet preparation. The release notes report a drop from 5,149 Python lines to 2,590. The comparison reported matching outcomes in 15 trials on five jobs. Version 2.0 cost 7% less in that comparison.

Versions 2.1 and 2.2 added chains of readers and a way to check quotations through Prefetch. [Batching a judge’s questions](../skills/datasets-frontier-bare-agents/references/full-guide.md#checking-a-finding) reduced 97 turns to 33 and elapsed time from 502 to 281 seconds in one trial. The judge’s cost **rose** from US$0.47 to US$0.61.

### Trace the earlier code

The predecessor catalogue associates the first reader, tool worker and packet builders with `391092f7`. On 4 December, `3cc88363` added the one-shot reader and `9b35f760` added calibration. The change at `f23a3d20` introduced the shared launcher code and retired the old reader and two packers. On 5 December, `052ee79b` added the review chain and `7d369023` added the batch bridge. These are provenance identifiers from the earlier project.

## 2.5 to 2.7 · What did the check actually prove?

The 2.5.0 import included [two worked examples](../skills/datasets-frontier-bare-agents/examples/README.md) and eight pairs of synthetic proposals. Every faulty proposal passed its simple example. A second input exposed each fault.

Three models judged each proposal three times per role. Independent review rejected 68 of 72 faulty submissions, accepted none and returned four invalid replies. Challenge also rejected 68 and supplied an exact counterexample every time. It accepted one faulty submission and returned three invalid replies. Each role assessed the same **eight** faulty proposals repeatedly.

Version 2.6 added drafted briefs and checks, plus a model ladder that could try another model after a failed check. A check drafted from a mistaken brief could certify that same mistake in a patch.

- In a [24-job study](../benchmarks/README.md#brief-check-and-ladder-study) with a simulated user, unread drafts led to 30 wrong patches in 48 attempts. Each passed its own check.
- With a corrected brief and Opus drafting the check, the study scripts got 47 of 48 right. A separate pass through the shipped commands got 23 of 24 right and stopped once. No one reviewed the drafted checks during those trials.

The 2.7 series tightened what counted as evidence. A crashed witness program could return the same exit code as a successful comparison. A match now requires exit 1 and the exact final line `WITNESS: MATCH`. The [longer change record at 1b533f36](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/blob/1b533f36953c6361fe8f38a38d81f4298098a524/CHANGELOG.md) preserves the individual fixes and records which platform checks were simulated.

## 2.8 · When a smaller job was enough

Version 2.8.0 added `build-review` and `read-write`. Each pair can stop early, with no automatic repair. Each worker stage also has a start-up probe. The optional `context` field lets a worker see relevant callers and tests alongside the files proposed for editing.

The [combined study tables](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/84c41325d40e154b2d7dc6414cae38fa00d1628d/benchmarks/results.json) show why there is a choice of recipes. In one study, six jobs had two wordings and three repeats per recipe. These are the original grades in `graded.scoring_sensitivity`.

| Recipe | Correct | Wrong | Stopped | Reported US$ |
|---|---:|---:|---:|---:|
| Quick | 20 | 14 | 2 | 0.57 |
| Review | 22 | 11 | 3 | 3.13 |
| Contest | 20 | 11 | 5 | 5.04 |
| Adversarial | 18 | 2 | 16 | 5.57 |

The adversarial route delivered 18 correct answers out of 20, but solved only half the 36 attempts. The original grading also imposed a 12-line limit absent from the brief. Removing it changed one quick and one contest result from wrong to correct.

In a separate comparison (`graded.paired_jobs`), precise wording passed 595 of 720 attempts against 312 of 720 for vague wording. It helped on 11 of 12 jobs. On the exception it passed only 6 of 60 attempts against 17 of 60. These are repeated trials on selected jobs.

## Keeping paid work through interruptions

- **A lost answer.** Version 2.8.2 blocked a second one-shot run from writing into an active answers folder. In 2.8.6, a finished answer blocked by a Windows file lock survived as a `.part` file named in its receipt.
- **A misleading success.** A historical review found 43 logs with a model swap. All 43 had counted as done. From 2.8.7 the launchers flag the swap and keep the answer for inspection. The total number of logs examined is unknown.
- **A failed restart.** In 2.8.9, a check that could not resume released its build name. On a [resumed workflow](../skills/datasets-frontier-bare-agents/references/workflows.md#resume-after-a-stop), matching completed batches can carry forward. Local checks run again. The original charge stays with the earlier run.

## 2.8.11 · Bringing two lines of work together

[Standalone 2.8.10](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/commit/efafcfe234906eefcb43c6d880a84b6f8a155baa) recorded the recovered interrupted-copy fix, receipt rule and isolated memory test in release #24. Version 2.8.11 keeps that work alongside the paired changes.

The [combined repository](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/84c41325d40e154b2d7dc6414cae38fa00d1628d/docs/architecture.md#source-history) imported standalone 2.8.9 at `27a8b39`. Its 2.8.10 revision `84c4132` paired the example builder with Prefetch 1.15.1, clarified how Claude Code finds an installed or copied skill, and documented discovery calls that can cost extra before a worker starts.

Two changes landed separately in this repository after that common base. **2.8.11 keeps both** and pairs the example builder with Prefetch 1.15.2.

1. [Completed adoption, e3934d3](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/commit/e3934d379156443158b4a9bbb4e9e2d60eed2dfb). When copying an earlier run’s answers into a new run, the workflow writes `pending` in `reused.json` before copying and `accepted` after the copy succeeds. The [regression test](../tests/test_workflow.py) interrupts the copy after the answer file arrives. A later run rejects that pending copy. A completed copy and older completed receipts without a state remain eligible.
2. [One wider packet, de421e2](https://github.com/Achillesfeel/Datasets-Frontier-Bare-Agents/commit/de421e2629966e0747eb3066f6938783c8c93914). The [handoff guide](../skills/datasets-frontier-bare-agents/references/commands.md#use-the-contract) requires the latest matching receipt to show success and an accepted `needs_context` reply. Prefetch can then build one wider packet for a fresh reader using the same root and brief. Plain feedback can guide a manual packet. Neither route adds a third pass.

## What can still be checked

The [eight fixture pairs](../benchmarks/pairs.json) and [288 verdict rows](../benchmarks/review-counts.json) are byte-for-byte the same in the first import, standalone `de421e2` and combined `84c4132`. The [offline checks](../benchmarks/README.md#check-it-yourself) replay the example programs and recount the verdicts. They cannot recreate the original model replies.

The [data dictionary](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/84c41325d40e154b2d7dc6414cae38fa00d1628d/benchmarks/README.md) distinguishes individual observations, aggregate counts and reported measurements. Some samples overlap. Adding them together would count some work twice.

[Current skill](../skills/datasets-frontier-bare-agents/SKILL.md) · [Release notes](../CHANGELOG.md) · [Benchmarks](../benchmarks/README.md)
