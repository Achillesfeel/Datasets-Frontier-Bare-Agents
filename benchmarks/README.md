# Did a second opinion help?

[Development history](../docs/HISTORY.md) · [Study guide](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/84c41325d40e154b2d7dc6414cae38fa00d1628d/benchmarks/README.md) · [Download the shared data](https://github.com/Achillesfeel/Datasets-Frontier-Agent-Workflows/blob/84c41325d40e154b2d7dc6414cae38fa00d1628d/benchmarks/results.json)

Yes. This benchmark tests whether a reviewer catches a faulty proposal that passes a quick check. It has eight small synthetic tasks, each with a reference, one correct proposal and one faulty one. Three Claude models judged each proposal three times in each role, which makes 288 reviews.

| Role | Correct accepted | Faulty rejected | Faulty accepted | Invalid replies |
|---|---:|---:|---:|---:|
| Independent review | 72 of 72 | 68 of 72 | 0 | 4 |
| Adversarial challenge | 72 of 72 | 68 of 72 | 1 | 3 |

`review` and `challenge` each rejected the faulty proposal in 68 of 72 assessments. Both roles accepted the eight correct proposals in all 72 assessments per role. The challenger, which must also supply a failing input, gave an exact counterexample in all 68 of its rejections. Keep strong local tests in the workflow as well.

## Check it yourself

From the Agent Workflows repository root, run both commands offline with Python 3.10 or later.

```sh
python -I -B benchmarks/score.py
python -I -B benchmarks/verify.py
```

- `score.py` recounts the totals from the [recorded outcomes](review-counts.json). Expect two rows, `review` and `challenge`.
- `verify.py` runs all 24 small programs. Expect `8 pairs checked`. Each task's three programs must agree on the smoke input, the simple case reviewers saw. On the witness, a hidden input, only the faulty one may differ.

Neither command calls a model.

## How it was run

- H, S and O in the data are Haiku 5.5, Sonnet 5.5 and Opus 5.6, all at medium effort and with no tools.
- Both roles saw the brief, the reference, one proposal and the smoke input.
- To run a blind trial of your own, label the proposal neutrally and use a fresh session each time. Hide the other proposal, the labels, the witness and the expected outputs.
- A challenge counted only with a real mismatch, the right expected and observed values, and a matching code citation. A script reran every supplied input.
- Replies were scored with the release parser. An invalid or incomplete reply counts as neither an acceptance nor a rejection.
- This is a small trial on synthetic code. Other code and prompts can give different results.

The tasks, inputs and checking code are original and released under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/). SPDX-License-Identifier CC0-1.0.

The [paging example](../skills/datasets-frontier-bare-agents/examples/README.md) shows a witness checker inside a workflow, and [What a real run did](../README.md#what-a-real-run-did) describes one recorded run of it.

## Brief, check and ladder study

This is the evidence for [Start from a brief](../skills/datasets-frontier-bare-agents/references/workflows.md#start-from-a-brief). It is separate from the fixtures above. `verify.py` and `score.py` do not check these figures.

The study used 24 fresh held-out repair jobs, each run twice. **The user was simulated**: a model holding the precise intent stood in for a person.

One-shot means one model, one attempt and no check. A brief is the written request. A check is a script that tests the patch. The `gated` ladder tries Haiku, then Sonnet, then Opus, one rung at a time. It stops at the first patch that passes the check, or with no answer after the last rung fails. With `stop_if_baseline_passes` set, a check that already passes on the untouched files ends the run before any rung, with nothing changed.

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

- With a corrected brief and Opus drafting the check (the 47 of 48 row), no patch was wrong and 1 run stopped without an answer. 35 runs ended in a patch, and 32 of those came from the Haiku rung. The other 12 correct runs rightly changed nothing or stopped. Cost was about US$0.12 a job.
- Those runs used the ladder Haiku, Sonnet, Opus with `check_model` set to Opus. They set `stop_if_baseline_passes` and `share_check_output` to `true`.
- The table used study scripts, not the shipped commands. The shipped `brief`, `check` and `run` commands were run once on all 24 jobs with a simulated user. With Opus drafting the check: 23 correct, 0 wrong, 1 stopped. With Sonnet: 19 correct, 3 wrong, 1 stopped and 1 refused, because its brief still had a line ending in a question mark, which marks a guess. In each wrong run, the reference answer fails the drafted check.
- Nobody read the drafted checks in any measured run. Reading the check is the step that would catch a wrong one.
- **Unread briefs.** With nothing corrected, the `gated` route delivered 30 wrong patches in 48 runs. Each passed its check, because the check was drafted from the same wrong brief.
- **The user's words are what count.** A full correction inserted or changed about 114 words in the draft. Ticking lines, answering lettered questions, giving one example or having a stronger model draft the brief showed no clear gain over the unread draft in one block of 24 runs each (6 to 9 of 24 correct).
- **Who drafts the check.** In the study scripts Sonnet gave 91 of 96 correct against 92 for Opus, with no wrong patch from either, at about half the cost a check. Through the commands Sonnet's runs delivered 3 wrong answers in 24 and Opus's none. Haiku could not draft a usable check for about half the jobs.
- **Precise requests.** A Sonnet or Opus one-shot fixed 36 of 36 runs that needed a fix (18 jobs, each run twice). The check and the ladder fixed 34 of 36 and stopped twice. Their gain was on runs where nothing should change: 6 of 6 left alone, against 2 of 6 for Sonnet and 4 of 6 for Opus. That rests on 3 such jobs run twice. The last 3 jobs could not be done as asked, so the right answer was to stop.
- **Where a check already exists** the ladder alone cost about US$0.01 a job. Drafting the check was the dear part (US$0.04 with Sonnet, US$0.09 with Opus).

## Function and whole-script check drafts

The one-function form did better: 42 to 44 valid checks of 48, against 35 to 38 for a whole script. Use the one-function form. [Draft the check from the brief](../skills/datasets-frontier-bare-agents/references/workflows.md#draft-the-check-from-the-brief) says which jobs can use it and how the job key `check_form` forces a form.

`workflow.py check` drafts a check as one function or as a whole script. Both forms were measured on 48 confirmed briefs, with a simulated user, and scored against hidden reference answers.

| Form | Model | Valid checks | Would have certified a wrong result |
|---|---|---|---|
| One function | Sonnet | 44 of 48 | 4 of 48 |
| One function | Opus | 42 of 48 | 6 of 48 |
| Whole script | Sonnet | 35 of 48 | 12 of 48 |
| Whole script | Opus | 38 of 48 | 9 of 48 |

In each whole-script row the two columns sum to 47 of 48. The source text for this table did not say what happened to the remaining check, and did not give the model versions. `score.py` and `verify.py` do not recount these figures.
